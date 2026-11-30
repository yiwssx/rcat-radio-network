#!/usr/bin/env python3
"""Check a protected static Staging candidate; never extract, deploy, or grant approval."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tarfile

ROOT = Path('/var/lib/rcat-radio-listener-stage')
COMPONENT = 'radio-listener-static-stage'
ARCHIVE = 'rrn-stage-listener-dist.tar.gz'
CSP = b'''<meta http-equiv="Content-Security-Policy" content="default-src 'self'; connect-src 'none'; media-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'">'''
MAX_BYTES = 64 * 1024 * 1024
REQUIRED = {
    'index.html', 'rcat-stage-profile.json',
    'images/RCAT.png', 'images/RCAT_Radio_Network_512x512.png',
    'images/rcat-campus-original.webp', 'fonts/NotoSansThai-VF.ttf', 'fonts/OFL.txt',
}
DIRECTORIES = {'.', 'assets', 'images', 'fonts'}


def unique_json(data):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate JSON field')
            result[key] = value
        return result
    return json.loads(data, object_pairs_hook=pairs)


def validate_receipt(data):
    receipt = unique_json(data)
    if not isinstance(receipt, dict) or set(receipt) != {
        'schema', 'component', 'source_sha', 'archive_sha256', 'verification',
    } or type(receipt['schema']) is not int or receipt['schema'] != 1:
        raise ValueError('Invalid approval receipt schema')
    if (receipt['component'] != COMPONENT
            or receipt['verification'] != 'operator-verified-signed-stage-artifact'
            or not isinstance(receipt['source_sha'], str)
            or not re.fullmatch(r'[0-9a-f]{40}', receipt['source_sha'])
            or not isinstance(receipt['archive_sha256'], str)
            or not re.fullmatch(r'[0-9a-f]{64}', receipt['archive_sha256'])):
        raise ValueError('Receipt not bound to exact operator-verified Stage source/archive')
    return receipt


def verify_archive(stream, receipt):
    digest = hashlib.sha256()
    size = 0
    for block in iter(lambda: stream.read(1024 * 1024), b''):
        size += len(block)
        if size > MAX_BYTES:
            raise ValueError('Archive too large')
        digest.update(block)
    if digest.hexdigest() != receipt['archive_sha256']:
        raise ValueError('Archive SHA-256 mismatch')
    stream.seek(0)
    files, seen, total, count = set(), set(), 0, 0
    with tarfile.open(fileobj=stream, mode='r:gz') as archive:
        for member in archive:
            count += 1
            name = member.name.removeprefix('./')
            if count > 256 or name in seen:
                raise ValueError('Too many or duplicate archive entries')
            seen.add(name)
            if member.isdir() and name in DIRECTORIES:
                continue
            if not member.isreg() or not (name in REQUIRED or re.fullmatch(
                r'assets/[A-Za-z0-9_.-]+\.(js|css)', name
            )):
                raise ValueError('Refuse non-static or unsafe archive entry')
            total += member.size
            if member.size <= 0 or total > MAX_BYTES:
                raise ValueError('Invalid expanded archive size')
            files.add(name)
            if name in ('index.html', 'rcat-stage-profile.json'):
                if member.size > 64 * 1024:
                    raise ValueError('Oversized Stage metadata')
                body = archive.extractfile(member).read()
                if name == 'index.html' and CSP not in body:
                    raise ValueError('No restrictive Stage CSP')
                if name == 'rcat-stage-profile.json' and unique_json(body) != {
                    'schema': 1, 'component': COMPONENT, 'source_sha': receipt['source_sha']
                }:
                    raise ValueError('Missing or mismatched Stage profile')
    if not REQUIRED <= files or not any(f.endswith('.js') for f in files) or not any(
        f.endswith('.css') for f in files
    ):
        raise ValueError('Incomplete static release')
    return digest.hexdigest()


def candidate_open(path):
    # The runner's downloaded candidate is not a root-approved Host receipt.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    stream = os.fdopen(fd, 'rb')
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        stream.close()
        raise ValueError('Unsafe candidate file type')
    return stream


def verify_candidate(directory, source_sha, archive_sha256):
    """Check unsigned publisher input/output bytes; never grant operator approval."""
    if not re.fullmatch(r'[0-9a-f]{40}', source_sha) or not re.fullmatch(
        r'[0-9a-f]{64}', archive_sha256
    ):
        raise ValueError('Expected exact Stage source SHA and archive SHA-256')
    if not stat.S_ISDIR(directory.lstat().st_mode) or set(
        path.name for path in directory.iterdir()
    ) != {ARCHIVE, ARCHIVE + '.sha256'}:
        raise ValueError('Candidate must contain exactly the Stage archive and checksum')
    with candidate_open(directory / (ARCHIVE + '.sha256')) as stream:
        expected = f'{archive_sha256}  {ARCHIVE}\n'.encode()
        if stream.read(len(expected) + 1) != expected:
            raise ValueError('Candidate checksum sidecar mismatch')
    with candidate_open(directory / ARCHIVE) as stream:
        return verify_archive(stream, {
            'source_sha': source_sha, 'archive_sha256': archive_sha256
        })


def protected_directory(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError('Unsafe directory ownership/mode')


def protected_open(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    stream = os.fdopen(fd, 'rb')
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1 or stat.S_IMODE(
        info.st_mode
    ) != 0o600:
        stream.close()
        raise ValueError('Unsafe protected file ownership/mode/type')
    return stream


def main():
    if os.geteuid() != 0:
        raise ValueError('Root-protected operator preflight only')
    protected_directory(ROOT)
    protected_directory(ROOT / 'inbox')
    with protected_open(ROOT / 'approval.json') as stream:
        data = stream.read(4097)
        if len(data) > 4096:
            raise ValueError('Oversized approval receipt')
        receipt = validate_receipt(data)
    with protected_open(ROOT / 'inbox' / (receipt['archive_sha256'] + '.tar.gz')) as stream:
        verify_archive(stream, receipt)
    print('RADIO_STAGE_ARCHIVE_STRUCTURE_AND_RECEIPT=PASS')
    print('SIGNATURE_VERIFICATION=EXTERNAL_OPERATOR_RECORD_NOT_PERFORMED')
    print('DEPLOYMENT_EXECUTED=false')


if __name__ == '__main__':
    try:
        if len(sys.argv) == 1:
            main()
        elif len(sys.argv) == 5 and sys.argv[1] == '--check-unsigned-candidate':
            verify_candidate(Path(sys.argv[2]), sys.argv[3], sys.argv[4])
            print('RADIO_STAGE_CANDIDATE_STRUCTURE_AND_EXACT_DIGEST=PASS')
            print('SIGNATURE_OR_OPERATOR_APPROVAL_VERIFIED=false')
        else:
            raise ValueError('Usage: rrn-stage-listener-admission.py [--check-unsigned-candidate DIR SOURCE_SHA SHA256]')
    except (ValueError, OSError, tarfile.TarError, EOFError) as error:
        raise SystemExit(f'BLOCKED: {error}')
