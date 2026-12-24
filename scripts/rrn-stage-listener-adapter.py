#!/usr/bin/python3 -I
"""Fixed local Stage operator adapter. Never an Issue handler or remote executor."""
import sys

if __name__ == '__main__':
    if not sys.flags.isolated:
        raise SystemExit('BLOCKED: use the reviewed isolated Python entrypoint')
    sys.dont_write_bytecode = True

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
import types
import urllib.request

HERE = Path(__file__).parent
ROOT = Path('/var/lib/rcat-radio-listener-stage')
COMPONENT = 'radio-listener-static-stage'
admission = None
UNIT = 'rcat-radio-listener-stage.service'
PORT = 18600
INTAKE_ROOT = Path('/var/lib/rcat-stage-intake')
INTAKE_POLICY = Path('/etc/rcat-stage-exec/l3-intake.json')
CUSTODY_VERIFICATION = 'protected-verified-signed-stage-custody'
BOUNDED_BASE = 'd45edd18ea5846dfb9914039212040853648293e'
BOUNDED_ARCHIVE = '1d585564c5c6aacc25fedcb7953940bf1cfd9b54fcbbd779cd83237e1aeb950d'
EXPECTED_ARGV = '/usr/bin/python3 -I -m http.server 18600 --bind 127.0.0.1 --directory /var/lib/rcat-radio-listener-stage/current'
TEMPLATE = HERE.parent / 'config/staging/rcat-radio-listener-stage.service.example'
UNIT_PATH = Path('/etc/systemd/system') / UNIT
SHA = re.compile(r'[0-9a-f]{40}')
DIGEST = re.compile(r'[0-9a-f]{64}')
NONCE = re.compile(r'[0-9a-f]{32}')
REQUEST_KEYS = {'schema', 'component', 'operation', 'request_id', 'machine_id', 'source_sha',
                'archive_sha256', 'expected_current', 'expected_previous', 'expected_journal_request_id', 'not_after'}


class Refused(ValueError):
    pass


class NotReady(Refused):
    pass


def load_admission():
    global admission
    path = HERE / 'rrn-stage-listener-admission.py'
    # Compile exact protected source bytes, never an unvalidated __pycache__.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and info.st_nlink == 1 and not info.st_mode & 0o022 and info.st_size <= 65536,
                'Unsafe admission source')
        source = stream.read(65537)
    require(len(source) <= 65536, 'Oversized admission source')
    module = types.ModuleType('radio_admission')
    module.__file__ = str(path)
    exec(compile(source, str(path), 'exec'), module.__dict__)
    require(module.ROOT == ROOT and module.COMPONENT == COMPONENT, 'Admission component identity mismatch')
    admission = module


def require(condition, message):
    if not condition:
        raise Refused(message)


# Unit tests import definitions in scratch; the actual CLI loads the sibling only
# after isolated root-owned source/path checks in main().
if __name__ != '__main__':
    load_admission()


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def check_dir(path, owner, mode=None):
    s = path.lstat()
    require(stat.S_ISDIR(s.st_mode) and s.st_uid == owner and not s.st_mode & 0o022
            and (mode is None or stat.S_IMODE(s.st_mode) == mode), 'Unsafe Stage directory')


def read_file(path, owner, limit, mode=0o600):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(f.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_uid == owner and s.st_nlink == 1
                and stat.S_IMODE(s.st_mode) == mode and s.st_size <= limit, 'Unsafe Stage file')
        value = f.read(limit + 1)
        require(len(value) <= limit, 'Oversized Stage file')
        return value


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_new(path, content, mode=0o600):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, 'wb') as f:
        os.fchmod(f.fileno(), mode)
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    sync_dir(path.parent)


def json_bytes(data):
    return (json.dumps(data, sort_keys=True, separators=(',', ':')) + '\n').encode()


def replace_json(path, data):
    fd, temporary = tempfile.mkstemp(prefix='.journal-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(json_bytes(data))
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
        sync_dir(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def port_entries(tcp, tcp6):
    result = []
    for family, text in ((4, tcp), (6, tcp6)):
        for line in text.splitlines()[1:]:
            columns = line.split()
            if len(columns) >= 10 and columns[3] == '0A':
                address, port = columns[1].split(':')
                if int(port, 16) == PORT:
                    result.append((family, address, columns[9]))
    return result


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def validate_unit_fields(fields):
    require(fields.get('FragmentPath') == str(UNIT_PATH) and fields.get('DropInPaths') == ''
            and fields.get('NeedDaemonReload') == 'no' and fields.get('LoadState') == 'loaded'
            and fields.get('UnitFileState') == 'static', 'Unsafe or unloaded Stage unit')
    execstart = fields.get('ExecStart', '')
    require(execstart.startswith('{ path=/usr/bin/python3 ; argv[]=' + EXPECTED_ARGV + ' ; ignore_errors=no ;')
            and execstart.count('path=') == 1 and execstart.count('argv[]=') == 1,
            'Loaded Stage ExecStart differs from reviewed unit')
    active = fields.get('ActiveState') == 'active'
    require(active or fields.get('ActiveState') == 'inactive', 'Stage unit not in a stable state')
    return active, int(fields.get('MainPID', ''))


class LocalRuntime:
    """Exactly this pre-installed unit and loopback port; no other commands."""
    machine_id = Path('/etc/machine-id')
    environment = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LANG': 'C', 'HOME': '/nonexistent'}

    def host_id(self):
        s = self.machine_id.lstat()
        require(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o022,
                'Unsafe local machine identity')
        return self.machine_id.read_text().strip()

    def command(self, *arguments):
        result = subprocess.run(['/usr/bin/systemctl', *arguments], check=True,
                                env=self.environment, capture_output=True, text=True, timeout=30)
        return result.stdout

    def inspect(self):
        require(read_file(UNIT_PATH, 0, 16384, 0o644) == TEMPLATE.read_bytes(),
                'Installed Stage unit differs from reviewed example')
        fields = dict(line.split('=', 1) for line in self.command(
            'show', '--no-pager', '-p', 'FragmentPath,DropInPaths,NeedDaemonReload,LoadState,UnitFileState,ActiveState,MainPID,ExecStart',
            UNIT).splitlines())
        active, pid = validate_unit_fields(fields)
        listeners = port_entries(Path('/proc/net/tcp').read_text(), Path('/proc/net/tcp6').read_text())
        if not active:
            require(pid == 0 and not listeners, 'Stage port occupied or unit identity inconsistent')
        else:
            require(pid > 0, 'Stage MainPID missing')
            if not listeners:
                raise NotReady('Stage listener not ready')
            require(len(listeners) == 1 and listeners[0][:2] == (4, '0100007F'),
                    'Stage port is not exclusively loopback')
            process = Path('/proc') / str(pid)
            require((process / 'cmdline').read_bytes() == b'\0'.join(
                part.encode() for part in EXPECTED_ARGV.split()) + b'\0',
                'Running Stage process command identity mismatch')
            exe = (process / 'exe').stat()
            python = Path('/usr/bin/python3').stat()
            require((exe.st_dev, exe.st_ino) == (python.st_dev, python.st_ino),
                    'Running Stage interpreter identity mismatch')
            owned = set()
            for fd in (process / 'fd').iterdir():
                try:
                    owned.add(os.readlink(fd))
                except FileNotFoundError:
                    continue
            require('socket:[' + listeners[0][2] + ']' in owned, 'Stage listener is not the reviewed unit')
        return active

    def start(self):
        if self.inspect():
            return
        self.command('start', UNIT)
        # Type=simple starts before bind; wait only for observation, never restart.
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                if self.inspect():
                    return
            except NotReady:
                pass
            time.sleep(0.2)
        raise Refused('Stage listener failed to become ready')

    def health(self, manifest):
        require(self.inspect(), 'Stage unit is not active')
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        deadline = time.monotonic() + 30
        for name, (size, digest) in dict(manifest, **{'': manifest['index.html']}).items():
            url = 'http://127.0.0.1:' + str(PORT) + '/' + name
            remaining = deadline - time.monotonic()
            require(remaining > 0, 'Stage health deadline exceeded')
            with opener.open(url, timeout=min(5, remaining)) as response:
                require(response.status == 200, 'Stage HTTP status failed')
                body = response.read(size + 1)
            require(len(body) == size and hashlib.sha256(body).hexdigest() == digest,
                    'Stage HTTP bytes differ from admitted release')
        require(self.inspect(), 'Stage listener changed during health verification')


class StageAdapter:
    def __init__(self, root, owner, runtime, now=time.time):
        self.root, self.owner, self.runtime, self.now = root, owner, runtime, now

    def read(self, path, limit=4096):
        return read_file(path, self.owner, limit)

    def read_json(self, path):
        return admission.unique_json(self.read(path))

    @contextmanager
    def lock(self):
        check_dir(self.root, self.owner, 0o755)
        for name, mode in (('inbox', 0o700), ('receipts', 0o700), ('transactions', 0o700), ('releases', 0o755)):
            check_dir(self.root / name, self.owner, mode)
        fd = os.open(self.root / 'lock', os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as f:
            s = os.fstat(f.fileno())
            require(stat.S_ISREG(s.st_mode) and s.st_uid == self.owner and s.st_nlink == 1
                    and stat.S_IMODE(s.st_mode) == 0o600, 'Unsafe Stage lock')
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    def target(self):
        target = self.read_json(self.root / 'target.json')
        machine = self.runtime.host_id()
        require(matches(NONCE, machine) and isinstance(target, dict) and type(target.get('schema')) is int and target == {
            'schema': 1, 'component': COMPONENT, 'machine_id': machine, 'port': PORT,
            'unit': UNIT, 'root': str(ROOT),
        }, 'Stage target identity mismatch')
        return machine

    def pointer(self, name):
        p = self.root / name
        try:
            s = p.lstat()
        except FileNotFoundError:
            return None
        require(stat.S_ISLNK(s.st_mode) and s.st_uid == self.owner, 'Unsafe Stage pointer')
        target = os.readlink(p)
        require(target.startswith('releases/') and matches(DIGEST, target[9:]), 'Unsafe Stage pointer target')
        digest = target[9:]
        check_dir(self.root / target, self.owner, 0o755)
        return digest

    def point(self, name, digest):
        p = self.root / name
        self.pointer(name)
        if digest is None:
            if p.is_symlink():
                p.unlink()
        else:
            check_dir(self.root / 'releases' / digest, self.owner, 0o755)
            tmp = self.root / ('.pointer-' + os.urandom(16).hex())
            try:
                tmp.symlink_to('releases/' + digest)
                os.replace(tmp, p)
            finally:
                if tmp.is_symlink():
                    tmp.unlink()
        sync_dir(self.root)

    def journal(self):
        p = self.root / 'journal.json'
        try:
            j = self.read_json(p)
        except FileNotFoundError:
            return None
        keys = {'schema', 'request_id', 'prior_request_id', 'operation', 'from', 'to', 'previous_before', 'next_previous', 'status'}
        require(isinstance(j, dict) and set(j) == keys and type(j['schema']) is int and j['schema'] == 1
                and matches(NONCE, j['request_id'])
                and (j['prior_request_id'] is None or matches(NONCE, j['prior_request_id'])) and j['operation'] in ('activate', 'rollback')
                and matches(DIGEST, j['to']) and j['status'] in ('pending', 'failed', 'healthy')
                and all(j[k] is None or matches(DIGEST, j[k]) for k in ('from', 'previous_before', 'next_previous')),
                'Unsafe Stage journal')
        consumed = self.read_json(self.root / 'transactions' / j['request_id'])
        require(isinstance(consumed, dict) and set(consumed) == REQUEST_KEYS
                and type(consumed['schema']) is int and consumed['schema'] == 1
                and consumed['request_id'] == j['request_id'] and consumed['operation'] == j['operation']
                and consumed['archive_sha256'] == j['to'] and consumed['expected_current'] == j['from']
                and consumed['expected_previous'] == j['previous_before']
                and consumed['expected_journal_request_id'] == j['prior_request_id']
                and consumed['component'] == COMPONENT and consumed['machine_id'] == self.runtime.host_id()
                and matches(SHA, consumed['source_sha']) and type(consumed['not_after']) is int,
                'Stage journal lacks its exact consumed transaction')
        return j

    def state(self):
        current, previous, j = self.pointer('current'), self.pointer('previous'), self.journal()
        if j is None:
            require(current is None and previous is None, 'Stage pointers lack trusted journal')
        elif j['status'] == 'healthy':
            require(current == j['to'] and previous == j['next_previous'], 'Stage pointer identity drift')
        else:
            require((current, previous) in ((j['from'], j['previous_before']),
                    (j['from'], j['next_previous']), (j['to'], j['next_previous'])),
                    'Unresolved Stage journal and pointer drift')
        return current, previous, j

    def receipt(self, path, digest, source=None, *, allow_custody=False):
        raw = self.read(path)
        receipt = admission.unique_json(raw)
        if allow_custody and isinstance(receipt, dict) and receipt.get('verification') == CUSTODY_VERIFICATION:
            # Validate the identical native schema without claiming manual verification.
            admission.validate_receipt(json_bytes(dict(receipt, verification='operator-verified-signed-stage-artifact')))
        else:
            receipt = admission.validate_receipt(raw)
        require(receipt['archive_sha256'] == digest and (source is None or receipt['source_sha'] == source),
                'Stage receipt identity mismatch')
        return receipt

    def custody_receipt(self, q):
        """Consume only matching, independently verified root-local intake evidence.

        No discovery, token minting, new transaction or inferred authorization.
        A missing not-yet-fetched candidate is a normal waiting state.
        """
        for path in (INTAKE_POLICY.parent, INTAKE_ROOT):
            for parent in (path, *path.parents):
                check_dir(parent, self.owner)
            check_dir(path, self.owner, 0o700)
        raw = self.read(INTAKE_POLICY, 8192)
        policy = admission.unique_json(raw)
        require(type(policy) is dict and set(policy) == {
            'kind', 'enabled', 'issued_at', 'expires_at', 'pending'
        } and policy['kind'] == 'rcat.stage.l3.intake.v1'
                and type(policy['enabled']) is bool and type(policy['pending']) is dict,
                'Invalid protected intake policy')
        if not policy['enabled']:
            return None
        def utc(value):
            require(isinstance(value, str) and re.fullmatch(
                r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z', value),
                'Invalid intake policy timestamp')
            return datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp()
        start, end = utc(policy['issued_at']), utc(policy['expires_at'])
        now = self.now()
        if now >= end:
            return None
        require(start <= now < end <= start + 30*86400, 'Invalid intake policy window')
        pin = policy['pending'].get('radio')
        if pin is None:
            return None
        def refresh():
            require(self.read(INTAKE_POLICY, 8192) == raw and self.now() < end,
                    'Radio authority changed or expired')
        return self._verified_custody(q, pin, refresh)

    def _verified_custody(self, q, pin, refresh, *, measure_only=False):
        # Both exact manual and explicitly enrolled bounded transactions use
        # the identical protected custody layout, receipt and archive verifier.
        keys = {'source', 'run_id', 'artifact_id', 'wrapper_digest', 'subject_digest'}
        require(type(pin) is dict and set(pin) in (keys, keys | {'event'})
                and pin.get('event', 'workflow_dispatch') in ('workflow_dispatch', 'push')
                and matches(SHA, pin['source'])
                and all(type(pin[k]) is int and pin[k] > 0 for k in ('run_id', 'artifact_id'))
                and all(isinstance(pin[k], str) and pin[k].startswith('sha256:')
                        and matches(DIGEST, pin[k][7:]) for k in ('wrapper_digest', 'subject_digest')),
                'Invalid Radio intake pins')
        require(pin['source'] == q['source_sha']
                and pin['subject_digest'] == 'sha256:' + q['archive_sha256'],
                'Radio intake does not match authorized transaction')
        fingerprint = hashlib.sha256(json.dumps(pin, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=True, allow_nan=False).encode('ascii')).hexdigest()
        custody = INTAKE_ROOT / ('radio-' + fingerprint)
        if not os.path.lexists(custody):
            return None
        check_dir(custody, self.owner, 0o700)
        require(set(p.name for p in custody.iterdir()) == {
            admission.ARCHIVE, 'bundle.jsonl', 'receipt.json'
        }, 'Unexpected Radio custody layout')
        evidence_path = custody / 'receipt.json'
        evidence_raw = self.read(evidence_path)
        evidence = admission.unique_json(evidence_raw)
        bundle = self.read(custody / 'bundle.jsonl', 1024*1024)
        require(bool(bundle) and evidence == {
            'kind': 'rcat.stage.l3.custody.v1', 'target': 'radio',
            'pins_digest': 'sha256:' + fingerprint, 'source': pin['source'],
            'run_id': pin['run_id'], 'artifact_id': pin['artifact_id'],
            'subject_digest': pin['subject_digest'],
            'bundle_digest': 'sha256:' + hashlib.sha256(bundle).hexdigest(),
            'deployment_executed': False,
        }, 'Radio verified custody receipt differs')
        data = self.read(custody / admission.ARCHIVE, admission.MAX_BYTES)
        receipt = {'schema': 1, 'component': COMPONENT, 'source_sha': q['source_sha'],
                   'archive_sha256': q['archive_sha256'], 'verification': CUSTODY_VERIFICATION}
        admission.verify_archive(io.BytesIO(data), receipt)
        refresh()
        require(int(self.now()) <= q['not_after'], 'Radio authority changed or expired')
        # Under the existing native lock, retain exact immutable signed archive.
        # A failed or interrupted copy cannot authorize an action.
        destination = self.root / 'inbox' / (q['archive_sha256'] + '.tar.gz')
        if os.path.lexists(destination):
            require(self.read(destination, admission.MAX_BYTES) == data,
                    'Existing Radio inbox differs from verified custody')
        elif not measure_only:
            write_new(destination, data)
        if measure_only:
            require(self.read(evidence_path) == evidence_raw, 'Radio custody receipt changed')
            refresh()
            return 'sha256:' + hashlib.sha256(evidence_raw).hexdigest()
        return receipt

    def candidate(self, receipt):
        # Snapshot bytes once from a protected descriptor, then re-use the exact same bytes.
        digest = receipt['archive_sha256']
        data = self.read(self.root / 'inbox' / (digest + '.tar.gz'), admission.MAX_BYTES)
        admission.verify_archive(io.BytesIO(data), receipt)
        files = {}
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
            for member in tar:
                if member.isdir():
                    continue
                require(member.type in (tarfile.REGTYPE, tarfile.AREGTYPE), 'Unsafe static archive entry type')
                name = member.name.removeprefix('./')
                files[name] = tar.extractfile(member).read()
        return files

    def manifest(self, files):
        return {name: (len(body), hashlib.sha256(body).hexdigest()) for name, body in files.items()}

    def check_tree(self, digest, files):
        root = self.root / 'releases' / digest
        check_dir(root, self.owner, 0o755)
        actual = set()
        for directory, subdirs, names in os.walk(root, followlinks=False):
            d = Path(directory)
            for subdir in subdirs:
                p = d / subdir
                check_dir(p, self.owner, 0o755)
                require(p.relative_to(root).as_posix() in ('assets', 'images', 'fonts'), 'Unexpected Stage directory')
            for name in names:
                p = d / name
                rel = p.relative_to(root).as_posix()
                require(rel in files and read_file(p, self.owner, len(files[rel]), 0o644) == files[rel],
                        'Installed Stage file drift')
                actual.add(rel)
        require(actual == set(files), 'Installed Stage tree incomplete')

    def known(self, digest):
        receipt = self.receipt(self.root / 'receipts' / (digest + '.json'), digest, allow_custody=True)
        files = self.candidate(receipt)
        self.check_tree(digest, files)
        return receipt, files

    def prepare(self, receipt, files):
        digest = receipt['archive_sha256']
        destination = self.root / 'releases' / digest
        receipt_path = self.root / 'receipts' / (digest + '.json')
        if os.path.lexists(destination) or os.path.lexists(receipt_path):
            existing, old_files = self.known(digest)
            require(existing == receipt and old_files == files, 'Existing release differs from admission')
            return
        temporary = Path(tempfile.mkdtemp(prefix='.new-', dir=destination.parent))
        try:
            for name, body in files.items():
                p = temporary / name
                if p.parent != temporary:
                    p.parent.mkdir(mode=0o755, exist_ok=True)
                    p.parent.chmod(0o755)
                write_new(p, body, 0o644)
            temporary.chmod(0o755)
            sync_dir(temporary)
            os.rename(temporary, destination)
            sync_dir(destination.parent)
            write_new(receipt_path, json_bytes(receipt))
            self.check_tree(digest, files)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)

    def request(self, machine, current, previous, journal, operation, *, bounded_request=None):
        q = self.read_json(self.root / 'transaction.json') if bounded_request is None else bounded_request
        now = int(self.now())
        require(isinstance(q, dict) and set(q) == REQUEST_KEYS and type(q['schema']) is int and q['schema'] == 1
                and q['component'] == COMPONENT and q['machine_id'] == machine
                and q['operation'] in ('activate', 'rollback') and (operation is None or q['operation'] == operation)
                and matches(NONCE, q['request_id']) and matches(SHA, q['source_sha'])
                and matches(DIGEST, q['archive_sha256']) and q['expected_current'] == current
                and q['expected_previous'] == previous
                and q['expected_journal_request_id'] == (journal['request_id'] if journal else None)
                and type(q['not_after']) is int and now <= q['not_after'] <= now + 1800,
                'Invalid, expired or mismatched Stage transaction')
        require(not os.path.lexists(self.root / 'transactions' / q['request_id']), 'Stage transaction replay refused')
        return q

    def preflight(self, operation=None, *, custody_receipt=None, bounded_request=None):
        machine = self.target()
        current, previous, j = self.state()
        q = self.request(machine, current, previous, j, operation, bounded_request=bounded_request)
        active = self.runtime.inspect()
        if q['operation'] == 'activate':
            require(j is None or j['status'] == 'healthy', 'Unresolved Stage transaction; explicit recovery required')
            require(q['archive_sha256'] != current, 'Refuse same-release activation')
            require(active == (current is not None), 'Stage current runtime identity mismatch')
            if current is not None:
                _, baseline = self.known(current)
                self.runtime.health(self.manifest(baseline))
            if custody_receipt is None:
                receipt = self.receipt(self.root / 'approval.json', q['archive_sha256'], q['source_sha'])
            else:
                require(custody_receipt['source_sha'] == q['source_sha']
                        and custody_receipt['archive_sha256'] == q['archive_sha256']
                        and custody_receipt['verification'] == CUSTODY_VERIFICATION,
                        'Verified custody transaction mismatch')
                receipt = custody_receipt
            files = self.candidate(receipt)
            next_previous = current
        else:
            require(j is not None, 'No Stage rollback baseline')
            if j['status'] == 'healthy':
                expected, next_previous = previous, current
            elif j['operation'] == 'activate':
                expected, next_previous = j['from'], j['previous_before']
            else:
                expected, next_previous = j['to'], j['next_previous']
            require(expected is not None and expected == q['archive_sha256'], 'Rollback target not the known prior release')
            receipt, files = self.known(expected)
            require(receipt['source_sha'] == q['source_sha'], 'Rollback source identity mismatch')
        return q, current, previous, next_previous, receipt, files, active

    def apply(self, operation, *, custody_receipt=None, bounded_request=None, before_consume=None):
        q, current, previous, next_previous, receipt, files, active = self.preflight(
            operation, custody_receipt=custody_receipt, bounded_request=bounded_request)
        if bounded_request is not None:
            require(operation=='activate' and custody_receipt is not None
                    and before_consume is not None, 'Incomplete bounded transaction')
            before_consume()
        require(int(self.now()) <= q['not_after'], 'Stage transaction expired during preflight')
        # O_EXCL consumes only the root-local request before any release/runtime write.
        write_new(self.root / 'transactions' / q['request_id'], json_bytes(q))
        j = {'schema': 1, 'request_id': q['request_id'], 'prior_request_id': q['expected_journal_request_id'],
             'operation': operation, 'from': current,
             'to': q['archive_sha256'], 'previous_before': previous, 'next_previous': next_previous, 'status': 'pending'}
        replace_json(self.root / 'journal.json', j)
        try:
            if operation == 'activate':
                self.prepare(receipt, files)
            require(self.runtime.inspect() == active, 'Stage runtime drift after preflight')
            self.point('previous', next_previous)
            self.point('current', q['archive_sha256'])
            self.runtime.start()
            self.runtime.health(self.manifest(files))
            self.check_tree(q['archive_sha256'], files)
        except Exception:
            replace_json(self.root / 'journal.json', dict(j, status='failed'))
            raise
        replace_json(self.root / 'journal.json', dict(j, status='healthy'))
        return {'status': 'healthy', 'source_sha': receipt['source_sha'], 'archive_sha256': j['to'],
                'previous_archive_sha256': next_previous, 'operation': operation}

    def accepted_chain(self, current, previous, journal):
        """Trace only healthy, consumed custody activations to the accepted archive."""
        require(journal['operation']=='activate' and journal['status']=='healthy'
                and journal['to']==current and journal['from']==previous
                and self.verify()['archive_sha256']==current,'Unsettled Radio baseline')
        request=journal['request_id']
        seen=set()
        while current!=BOUNDED_ARCHIVE:
            receipt,_=self.known(current)
            require(receipt['verification']==CUSTODY_VERIFICATION
                    and receipt['source_sha'] not in seen and matches(DIGEST,previous)
                    and matches(NONCE,request),'Unverified Radio predecessor')
            seen.add(receipt['source_sha'])
            before=self.known(previous)[0]['source_sha']
            consumed=self.read_json(self.root/'transactions'/request)
            saved=self.read_json(self.root/('bounded-activation-'+before+'.json'))
            require(type(consumed) is dict and set(consumed)==REQUEST_KEYS
                    and consumed['schema']==1 and consumed['component']==COMPONENT
                    and consumed['operation']=='activate' and consumed['request_id']==request
                    and consumed['machine_id']==self.runtime.host_id()
                    and consumed['archive_sha256']==current and consumed['source_sha']==receipt['source_sha']
                    and consumed['expected_current']==previous
                    and type(saved) is dict and set(saved)=={'transaction','authority_digest'}
                    and saved['transaction']==consumed
                    and re.fullmatch(r'sha256:[0-9a-f]{64}',saved['authority_digest']),
                    'Broken Radio acceptance chain')
            request=consumed['expected_journal_request_id']
            current,previous=previous,consumed['expected_previous']
        require(seen and BOUNDED_BASE not in seen and matches(NONCE,request)
                and self.known(current)[0]['source_sha']==BOUNDED_BASE,
                'Missing accepted Radio anchor')
        anchor=self.read_json(self.root/'transactions'/request)
        require(anchor['archive_sha256']==current and anchor['source_sha']==BOUNDED_BASE
                and anchor['request_id']==request and anchor['machine_id']==self.runtime.host_id(),
                'Radio anchor transaction differs')
        return seen|{BOUNDED_BASE},request

    def poll_bounded(self, current, previous, journal, *, measure_only=False):
        """One separately root-enrolled activation from protected L3 custody.

        Never write the shared intake policy or replace an existing manual
        transaction. Use the same native transaction and journal path.
        """
        auth_path=self.root/'bounded-activation.json'
        raw=self.read(auth_path,8192)
        a=admission.unique_json(raw)
        machine=self.target()
        keys={'kind','machine_id','request_id','authority_digest','baseline',
              'expected_current','expected_previous','expected_journal_request_id',
              'issued_at','expires_at'}
        successor=type(a) is dict and a.get('kind')=='rcat.radio.stage.bounded-activation.v2'
        require(type(a) is dict and set(a)==keys
                and (successor or a['kind']=='rcat.radio.stage.bounded-activation.v1')
                and a['machine_id']==machine and matches(NONCE,a['request_id'])
                and ((successor and matches(SHA,a['baseline']) and a['baseline'] not in (BOUNDED_BASE,'0'*40)
                      and matches(DIGEST,a['expected_current']) and a['expected_current']!=BOUNDED_ARCHIVE)
                     or (not successor and a['baseline']==BOUNDED_BASE and a['expected_current']==BOUNDED_ARCHIVE))
                and (a['expected_previous'] is None or matches(DIGEST,a['expected_previous']))
                and matches(NONCE,a['expected_journal_request_id'])
                and isinstance(a['authority_digest'],str) and a['authority_digest'].startswith('sha256:')
                and matches(DIGEST,a['authority_digest'][7:]),'Invalid bounded Radio authorization')
        def utc(value):
            require(isinstance(value,str) and re.fullmatch(
                r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z',value),
                'Invalid bounded timestamp')
            return datetime.strptime(value,'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp()
        start,end=utc(a['issued_at']),utc(a['expires_at'])
        require(start<=self.now() and start<end<=start+30*86400,'Invalid bounded authorization window')
        marker=self.root/('bounded-activation-'+a['baseline']+'.json')
        authority='sha256:'+hashlib.sha256(raw).hexdigest()
        if os.path.lexists(marker):
            saved=self.read_json(marker)
            require(type(saved) is dict and set(saved)=={'authority_digest','transaction'}
                    and saved['authority_digest']==authority and type(saved['transaction']) is dict
                    and saved['transaction'].get('request_id')==a['request_id']
                    and journal is not None and journal['request_id']==a['request_id']
                    and journal['status']=='healthy'
                    and self.read_json(self.root/'transactions'/a['request_id'])==saved['transaction'],
                    'Bounded Radio activation requires reconciliation')
            return {'status':'no_pending_activation','operation':'poll'}
        if self.now()>=end:
            return {'status':'expired_activation','operation':'poll'}
        require(current==a['expected_current'] and previous==a['expected_previous']
                and journal is not None and journal['request_id']==a['expected_journal_request_id']
                and journal['status']=='healthy','Accepted Radio baseline differs')
        require(self.known(current)[0]['source_sha']==a['baseline'],'Accepted Radio source differs')
        seen,manual_id=({BOUNDED_BASE},journal['request_id'])
        if successor:
            seen,manual_id=self.accepted_chain(current,previous,journal)
        # A still-unconsumed manual transaction is never overridden by automation.
        manual=self.root/'transaction.json'
        manual_raw=self.read(manual) if os.path.lexists(manual) else None
        if manual_raw is not None:
            q=admission.unique_json(manual_raw)
            require(type(q) is dict and set(q)==REQUEST_KEYS and matches(NONCE,q['request_id'])
                    and q['request_id']==manual_id
                    and self.read_json(self.root/'transactions'/q['request_id'])==q,
                    'Manual Radio transaction requires reconciliation')
        for path in (INTAKE_POLICY.parent,INTAKE_ROOT):
            for parent in (path,*path.parents):
                check_dir(parent,self.owner)
            check_dir(path,self.owner,0o700)
        companion=INTAKE_POLICY.with_name('l3-discovery-window.json')
        parent_raw=self.read(INTAKE_POLICY,8192)
        comp_raw=self.read(companion,8192)
        p=admission.unique_json(parent_raw)
        c=admission.unique_json(comp_raw)
        require('sha256:'+hashlib.sha256(comp_raw).hexdigest()==a['authority_digest']
                and type(p) is dict and set(p)=={'kind','enabled','issued_at','expires_at','pending'}
                and p['kind']=='rcat.stage.l3.intake.v1' and p['enabled'] is True
                and type(p['pending']) is dict and 'radio' not in p['pending']
                and type(c) is dict and set(c)=={'kind','intake_policy_digest','issued_at','expires_at','pending'}
                and c['kind']=='rcat.stage.l3.bounded-pilot.v1'
                and c['intake_policy_digest']=='sha256:'+hashlib.sha256(parent_raw).hexdigest()
                and type(c['pending']) is dict and type(c['pending'].get('radio')) is dict,
                'Bounded Radio intake authority differs')
        enrollment=c['pending']['radio']
        legacy_keys={'baseline','bridge'}
        fields=set(enrollment)
        exact_keys=legacy_keys|{'source','tree'}
        transition=fields==exact_keys|{'release_scope','bridge_tree'}
        exact=fields==exact_keys or transition
        # The root-owned, digest-bound companion is created only after
        # authenticated Git/L3 validation of the exact publisher tooling edge.
        # Keep the historical v2 direct-successor contract unless that proof
        # is supplied; the adapter never treats a tooling commit as runtime.
        require((fields==legacy_keys or exact)
                and enrollment['baseline']==a['baseline']
                and matches(SHA,enrollment['bridge'])
                and (not successor or (exact and (transition or enrollment['bridge']==a['baseline'])))
                and (not transition or (successor
                     and enrollment['release_scope'] in ('reviewed-product-v1','reviewed-component-v2')
                     and matches(SHA,enrollment['bridge_tree'])
                     and '0'*40 not in (enrollment['bridge'],enrollment['bridge_tree'])
                     and enrollment['bridge']!=a['baseline']
                     and enrollment['bridge_tree']!=enrollment['tree'])),
                'Bounded Radio intake enrollment differs')
        if exact:
            # Shared L3 verifies the immutable commit/tree independently. The
            # exact tree pin stays bound by the raw companion authority digest.
            require(matches(SHA,enrollment['source']) and matches(SHA,enrollment['tree'])
                    and enrollment['source'] not in seen and enrollment['source']!=enrollment['bridge']
                    and '0'*40 not in (enrollment['source'],enrollment['tree']),
                    'Invalid exact Radio enrollment')
        require(not measure_only or exact, 'Exact Radio enrollment required for measurement')
        limit=min(end,utc(c['expires_at']),utc(p['expires_at']))
        require(utc(p['issued_at'])<=utc(c['issued_at'])<=self.now()<limit,
                'Bounded Radio intake expired or inactive')
        prefix='radio-bounded-'+a['baseline']
        resolved=INTAKE_ROOT/(prefix+'.resolved.json')
        if not os.path.lexists(resolved):
            return {'status':'waiting_verified_custody','operation':'poll'}
        resolved_raw=self.read(resolved,8192)
        attempt=INTAKE_ROOT/(prefix+'.attempt')
        attempt_raw=self.read(attempt,8192)
        record=admission.unique_json(resolved_raw)
        require(type(record) is dict and set(record)=={'kind','authority_digest','pins','deployment_executed'}
                and record['kind']=='rcat.stage.l3.bounded-custody.v1'
                and record['authority_digest']==a['authority_digest'] and record['deployment_executed'] is False,
                'Bounded Radio custody differs')
        pin=record['pins']
        require(type(pin) is dict and set(pin)=={'source','run_id','artifact_id','wrapper_digest','subject_digest','event'}
                and pin['event']=='push' and matches(SHA,pin['source'])
                and pin['source'] not in (BOUNDED_BASE,enrollment['bridge'])
                and (not exact or pin['source']==enrollment['source'])
                and isinstance(pin['subject_digest'],str) and pin['subject_digest'].startswith('sha256:')
                and matches(DIGEST,pin['subject_digest'][7:])
                and admission.unique_json(attempt_raw)=={'authority_digest':a['authority_digest'],'source':pin['source']},
                'Bounded Radio candidate differs')
        q={'schema':1,'component':COMPONENT,'operation':'activate','request_id':a['request_id'],
           'machine_id':machine,'source_sha':pin['source'],'archive_sha256':pin['subject_digest'][7:],
           'expected_current':current,'expected_previous':previous,
           'expected_journal_request_id':journal['request_id'],
           'not_after':min(int(limit)-1,int(self.now())+1800)}
        def refresh():
            require(self.now()<limit and int(self.now())<=q['not_after']
                    and self.read(auth_path,8192)==raw and self.read(INTAKE_POLICY,8192)==parent_raw
                    and self.read(companion,8192)==comp_raw and self.read(resolved,8192)==resolved_raw
                    and self.read(attempt,8192)==attempt_raw
                    and ((manual_raw is None and not os.path.lexists(manual)) or
                         (manual_raw is not None and self.read(manual)==manual_raw)),
                    'Bounded Radio authority changed')
        refresh()
        receipt=self._verified_custody(q,pin,refresh,measure_only=measure_only)
        if receipt is None:
            return {'status':'waiting_verified_custody','operation':'poll'}
        if measure_only:
            return {'status':'ready','operation':'measure-bounded-candidate',
                    'source':pin['source'],'bridge':enrollment['bridge'],
                    'source_tree':enrollment['tree'],'runtime_base':enrollment['baseline'],
                    'evidence_digest':receipt}
        def consume():
            refresh()
            write_new(marker,json_bytes({'authority_digest':authority,'transaction':q}))
        return self.apply('activate',custody_receipt=receipt,bounded_request=q,before_consume=consume)

    def measure_bounded_candidate(self):
        """Check exact protected state and custody without preparing or starting Stage."""
        self.target()
        current, previous, journal = self.state()
        require(journal is not None and journal['status'] == 'healthy',
                'No healthy accepted Radio baseline')
        if not os.path.lexists(self.root / 'bounded-activation.json'):
            return {'status':'no_pending_activation','operation':'measure-bounded-candidate'}
        result = self.poll_bounded(current, previous, journal, measure_only=True)
        return dict(result, operation='measure-bounded-candidate')

    def poll_activation(self, *, from_custody=False):
        """Use only the existing root-authorized transaction; never mint one."""
        self.target()
        current, previous, journal = self.state()
        require(journal is None or journal['status'] == 'healthy',
                'Unresolved Stage transaction; explicit recovery required')
        if from_custody and os.path.lexists(self.root/'bounded-activation.json'):
            return self.poll_bounded(current,previous,journal)
        try:
            q = self.read_json(self.root / 'transaction.json')
        except FileNotFoundError:
            return {'status': 'no_pending_activation', 'operation': 'poll'}
        require(isinstance(q, dict) and set(q) == REQUEST_KEYS
                and type(q['schema']) is int and q['schema'] == 1
                and q['component'] == COMPONENT and q['machine_id'] == self.runtime.host_id()
                and q['operation'] in ('activate', 'rollback')
                and matches(NONCE, q['request_id']) and matches(SHA, q['source_sha'])
                and matches(DIGEST, q['archive_sha256']) and type(q['not_after']) is int,
                'Invalid Stage transaction')
        consumed_path = self.root / 'transactions' / q['request_id']
        if os.path.lexists(consumed_path):
            require(self.read_json(consumed_path) == q and journal is not None
                    and journal['request_id'] == q['request_id'],
                    'Stage transaction replay refused')
            return {'status': 'no_pending_activation', 'operation': 'poll'}
        if q['operation'] == 'rollback':
            # Automatic polling must never execute an explicit recovery action.
            return {'status': 'manual_rollback_pending', 'operation': 'poll'}
        if q['not_after'] < int(self.now()):
            return {'status': 'expired_activation', 'operation': 'poll'}
        if from_custody:
            q = self.request(self.runtime.host_id(), current, previous, journal, 'activate')
            require(q['archive_sha256'] != current, 'Refuse same-release activation')
            receipt = self.custody_receipt(q)
            if receipt is None:
                return {'status': 'waiting_verified_custody', 'operation': 'poll'}
            return self.apply('activate', custody_receipt=receipt)
        return self.apply('activate')

    def verify(self):
        self.target()
        current, previous, j = self.state()
        require(j is not None and j['status'] == 'healthy' and current is not None, 'No healthy Stage journal')
        receipt, files = self.known(current)
        self.runtime.health(self.manifest(files))
        return {'status': 'healthy', 'source_sha': receipt['source_sha'], 'archive_sha256': current,
                'previous_archive_sha256': previous, 'operation': 'verify'}


def protected_source():
    # Only the root-owned reviewed local installation can execute production mode.
    for p in (HERE.absolute(), TEMPLATE.absolute().parent, ROOT.parent, UNIT_PATH.parent):
        for directory in (p, *p.parents):
            check_dir(directory, 0)
    for p in (Path(__file__), HERE / 'rrn-stage-listener-admission.py', TEMPLATE):
        s = p.lstat()
        require(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o022,
                'Untrusted installed adapter source')


def main():
    require(os.geteuid() == 0, 'Local root operator only')
    require(len(sys.argv) == 2 and sys.argv[1] in ('--preflight', '--activate', '--verify', '--rollback', '--poll-activation', '--poll-custody-activation',
                                               '--measure-bounded-candidate'),
            'Only fixed local Stage actions are accepted')
    protected_source()
    load_admission()
    adapter = StageAdapter(ROOT, 0, LocalRuntime())
    action = sys.argv[1][2:]
    with adapter.lock():
        if action == 'preflight':
            q, *_ = adapter.preflight()
            result = {'status': 'ready', 'source_sha': q['source_sha'], 'archive_sha256': q['archive_sha256'],
                      'operation': 'preflight'}
        elif action in ('poll-activation', 'poll-custody-activation'):
            result = adapter.poll_activation(from_custody=action == 'poll-custody-activation')
        elif action == 'measure-bounded-candidate':
            result = adapter.measure_bounded_candidate()
        elif action == 'verify':
            result = adapter.verify()
        else:
            result = adapter.apply(action)
    print(json.dumps(dict(result, production_execution_enabled=False), sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        # No raw Host paths, subprocess output, environment or untrusted response bodies.
        print('BLOCKED: ' + (str(error) if isinstance(error, Refused) else type(error).__name__), file=sys.stderr)
        raise SystemExit(1)
