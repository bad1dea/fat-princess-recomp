#!/usr/bin/env python3
"""Recover a PS3 NPDRM ELF using a supplied RPCS3 key-vault source and local RAP.

Restricted to ELF64 BE, NPDRM key revision 1. No game keys are embedded or
printed. Implements the format described by RPCS3 Crypto/unself.cpp and
scetool sce.h. Requires every loadable segment HMAC to verify. Reports
non-loadable section and whole-file digest differences separately.
"""
import argparse
import hashlib
import hmac
import json
from pathlib import Path
import re
import struct
import zlib
from Crypto.Cipher import AES


def constant(header, name):
    match = re.search(r'\b' + name + r'\[0x10\]\s*=\s*\{([^}]+)', header)
    if not match:
        raise ValueError(f'constant {name} missing')
    return bytes(int(x, 16) for x in re.findall(r'0x([0-9a-fA-F]{2})', match[1]))


def rap_key(rap, header):
    if len(rap) != 16:
        raise ValueError('RAP must contain exactly 16 bytes')
    key = bytearray(AES.new(constant(header, 'RAP_KEY'), AES.MODE_ECB).decrypt(rap))
    box, e1, e2 = (constant(header, n) for n in ('RAP_PBOX', 'RAP_E1', 'RAP_E2'))
    for _ in range(5):
        for pos in box:
            key[pos] ^= e1[pos]
        for i in range(15, 0, -1):
            key[box[i]] ^= key[box[i - 1]]
        borrow = 0
        for pos in box:
            value = (key[pos] - borrow) & 255
            if borrow != 1 or value != 255:
                borrow = int(value < e2[pos])
            key[pos] = (value - e2[pos]) & 255
    return bytes(key)


def ctr(key, iv, data):
    return AES.new(key, AES.MODE_CTR, nonce=b'', initial_value=int.from_bytes(iv, 'big')).decrypt(data)


def decrypt(source, vault_cpp, vault_h, rap_dir):
    data = source.read_bytes()
    magic, version, rev, typ, meta, header_size, elf_size = struct.unpack_from('>IIHHIQQ', data)
    if magic != 0x53434500 or rev != 1 or typ != 1:
        raise ValueError('only retail SELF revision 1 supported')
    _, app, elf, phdr, shdr, _, _, ctrl, ctrl_size = struct.unpack_from('>9Q', data, 32)
    if struct.unpack_from('>I', data, app + 12)[0] != 8:
        raise ValueError('only NPDRM program type supported')
    if data[elf:elf + 6] != b'\x7fELF\x02\x02':
        raise ValueError('only ELF64 big endian supported')
    if header_size > len(data) or elf_size > 512 * 1024 * 1024:
        raise ValueError('invalid SELF size')
    h = vault_h.read_text()
    cpp = vault_cpp.read_text()
    match = re.search(r'sk_NPDRM_arr.emplace_back\([^;]+?0x0001, KEY_NPDRM,\s*"([0-9A-F]+)",\s*"([0-9A-F]+)"', cpp)
    if not match:
        raise ValueError('NPDRM revision 1 vault entry missing')
    erk, riv = (bytes.fromhex(x) for x in match.groups())
    npd = None
    expected_elf_hash = None
    off = ctrl
    while off < ctrl + ctrl_size:
        kind, size, _ = struct.unpack_from('>IIQ', data, off)
        if size < 16 or off + size > ctrl + ctrl_size:
            raise ValueError('invalid control record')
        if kind == 3:
            npd = data[off + 16:off + size]
        if kind == 2:
            expected_elf_hash = data[off + 36:off + 56].hex()
        off += size
    info = data[meta + 32:meta + 96]
    content_id = None
    license_type = None
    if npd is not None:
        license_type = struct.unpack_from('>I', npd, 8)[0]
        content_id = npd[16:64].rstrip(b'\0').decode('ascii')
        if license_type in (1, 2):
            klic = rap_key((rap_dir / (content_id + '.rap')).read_bytes(), h)
        elif license_type == 3:
            klic = constant(h, 'NP_KLIC_FREE')
        else:
            raise ValueError(f'unsupported license {license_type}')
        layer_key = AES.new(constant(h, 'NP_KLIC_KEY'), AES.MODE_ECB).decrypt(klic)
        info = AES.new(layer_key, AES.MODE_CBC, bytes(16)).decrypt(info)
    info = AES.new(erk, AES.MODE_CBC, riv).decrypt(info)
    if info[16:32] != bytes(16) or info[48:64] != bytes(16):
        raise ValueError('metadata padding check failed; wrong key or RAP')
    metadata = ctr(info[:16], info[32:48], data[meta + 96:header_size])
    section_count, key_count = struct.unpack_from('>II', metadata, 12)
    keys_start = 32 + section_count * 48
    if keys_start + key_count * 16 > len(metadata):
        raise ValueError('metadata table outside header')
    keys = metadata[keys_start:keys_start + key_count * 16]
    phoff, shoff = struct.unpack_from('>QQ', data, elf + 32)
    phsize, phnum, shsize, shnum = struct.unpack_from('>4H', data, elf + 54)
    result = bytearray(elf_size)
    records = []
    for i in range(section_count):
        record = struct.unpack_from('>QQ8I', metadata, 32 + i * 48)
        start, size, kind, index, hashed, hashidx, encrypted, keyidx, ividx, compressed = record
        if start + size > len(data):
            raise ValueError('section outside SELF')
        blob = data[start:start + size]
        if encrypted == 3:
            if max(keyidx, ividx) >= key_count:
                raise ValueError('key index outside table')
            blob = ctr(keys[keyidx * 16:(keyidx + 1) * 16], keys[ividx * 16:(ividx + 1) * 16], blob)
        if hashed == 2:
            base = hashidx * 16
            expected = keys[base:base + 20]
            computed = hmac.new(keys[base + 32:base + 96], blob, hashlib.sha1).digest()
            if not hmac.compare_digest(expected, computed) and kind == 2:
                raise ValueError(f'section {i} HMAC mismatch: type={kind} program={index} offset={start:#x} size={size:#x} encrypted={encrypted} hashidx={hashidx}')
        if compressed == 2:
            blob = zlib.decompress(blob)
        if kind == 2:
            if index >= phnum:
                raise ValueError('program index outside table')
            dest, _, _, length = struct.unpack_from('>4Q', data, phdr + index * phsize + 8)
            if length != len(blob) or dest + length > len(result):
                raise ValueError('reconstructed segment length mismatch')
            result[dest:dest + length] = blob
        elif kind in (1, 3):
            # These retail files do not validate their non-loadable metadata.
            # Match scetool: reconstruct program data and the SELF's separate
            # section-header copy; leave unrecovered .comment/.shstrtab zero.
            pass
        else:
            raise ValueError(f'unhandled metadata section type {kind}')
        records.append(dict(index=i, program_index=index, self_offset=start, size=size,
                            compressed=compressed, hmac_verified=hashed == 2 and hmac.compare_digest(expected, computed)))
    result[:64] = data[elf:elf + 64]
    result[phoff:phoff + phnum * phsize] = data[phdr:phdr + phnum * phsize]
    if shnum:
        result[shoff:shoff + shnum * shsize] = data[shdr:shdr + shnum * shsize]
    actual_hash = hashlib.sha1(result).hexdigest()
    report = dict(source=str(source), source_sha256=hashlib.sha256(data).hexdigest(),
                  content_id=content_id, license_type=license_type, sections=records,
                  non_loadable_tail_recovered=False,
                  elf_sha256=hashlib.sha256(result).hexdigest(), elf_sha1=actual_hash,
                  declared_elf_sha1=expected_elf_hash,
                  declared_elf_sha1_matches=actual_hash == expected_elf_hash)
    return result, report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('input', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--vault-cpp', type=Path, default=Path('private/rpcs3-key_vault.cpp'))
    p.add_argument('--vault-h', type=Path, default=Path('private/rpcs3-key_vault.h'))
    p.add_argument('--rap-dir', type=Path, required=True)
    a = p.parse_args()
    if a.input.resolve() == a.output.resolve() or a.output.exists():
        p.error('output must be a new path different from the input')
    result, report = decrypt(a.input, a.vault_cpp, a.vault_h, a.rap_dir)
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with a.output.open('xb') as f:
        f.write(result)
    a.output.with_suffix('.decrypt.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
