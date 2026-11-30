import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('rrn_stage', Path(__file__).with_name('rrn-stage-listener-admission.py'))
stage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stage)
SOURCE = '1' * 40


def candidate(overrides=None, link=False):
    files = {name: b'fixture' for name in stage.REQUIRED}
    files['index.html'] = b'<head>' + stage.CSP + b'</head>'
    files['rcat-stage-profile.json'] = json.dumps({
        'schema': 1, 'component': stage.COMPONENT, 'source_sha': SOURCE
    }).encode()
    files.update({'assets/index.js': b'const offline = true;', 'assets/index.css': b'body{}'})
    files.update(overrides or {})
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode='w:gz') as archive:
        for name, content in files.items():
            entry = tarfile.TarInfo('./' + name)
            entry.size = len(content)
            archive.addfile(entry, io.BytesIO(content))
        if link:
            entry = tarfile.TarInfo('./assets/unsafe.js')
            entry.type = tarfile.SYMTYPE
            entry.linkname = '/etc/passwd'
            archive.addfile(entry)
    value = stream.getvalue()
    receipt = stage.validate_receipt(json.dumps({
        'schema': 1, 'component': stage.COMPONENT, 'source_sha': SOURCE,
        'archive_sha256': hashlib.sha256(value).hexdigest(),
        'verification': 'operator-verified-signed-stage-artifact'
    }))
    return io.BytesIO(value), receipt


class AdmissionTests(unittest.TestCase):
    def test_exact_static_candidate(self):
        stream, receipt = candidate()
        self.assertEqual(stage.verify_archive(stream, receipt), receipt['archive_sha256'])

    def test_digest_mismatch(self):
        stream, receipt = candidate()
        receipt['archive_sha256'] = '0' * 64
        with self.assertRaises(ValueError):
            stage.verify_archive(stream, receipt)

    def test_source_mismatch(self):
        stream, receipt = candidate()
        receipt['source_sha'] = '2' * 40
        with self.assertRaises(ValueError):
            stage.verify_archive(stream, receipt)

    def test_production_or_unapproved_receipt(self):
        _, receipt = candidate()
        for invalid in ('production', 'unsigned'):
            receipt['verification'] = invalid
            with self.assertRaises(ValueError):
                stage.validate_receipt(json.dumps(receipt))
        with self.assertRaises(ValueError):
            stage.validate_receipt('{"schema":1,"schema":1}')

    def test_unsafe_entries_and_live_station_data(self):
        for name in ('../etc/passwd', 'radio-metadata.json', 'radio-schedule.json', 'private.env', 'other.html'):
            stream, receipt = candidate({name: b'unsafe'})
            with self.assertRaises(ValueError):
                stage.verify_archive(stream, receipt)
        stream, receipt = candidate(link=True)
        with self.assertRaises(ValueError):
            stage.verify_archive(stream, receipt)

    def test_unsigned_publisher_candidate_exact_files_and_binding(self):
        stream, receipt = candidate()
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            archive = directory / stage.ARCHIVE
            checksum = directory / (stage.ARCHIVE + '.sha256')
            archive.write_bytes(stream.getvalue())
            checksum.write_text(f"{receipt['archive_sha256']}  {stage.ARCHIVE}\n")
            self.assertEqual(stage.verify_candidate(directory, SOURCE, receipt['archive_sha256']),
                             receipt['archive_sha256'])
            for invalid_source in ('main', '0' * 40):
                with self.assertRaises(ValueError):
                    stage.verify_candidate(directory, invalid_source, receipt['archive_sha256'])
            with self.assertRaises(ValueError):
                stage.verify_candidate(directory, SOURCE, '0' * 64)
            extra = directory / 'unexpected.txt'
            extra.write_text('unexpected')
            with self.assertRaises(ValueError):
                stage.verify_candidate(directory, SOURCE, receipt['archive_sha256'])
            extra.unlink()
            checksum.write_text(f"{receipt['archive_sha256']}  other.tar.gz\n")
            with self.assertRaises(ValueError):
                stage.verify_candidate(directory, SOURCE, receipt['archive_sha256'])

    def test_unsigned_publisher_candidate_rejects_links(self):
        stream, receipt = candidate()
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / 'candidate'
            directory.mkdir()
            backing = Path(tmp) / 'other-archive'
            backing.write_bytes(stream.getvalue())
            (directory / stage.ARCHIVE).symlink_to(backing)
            (directory / (stage.ARCHIVE + '.sha256')).write_text(
                f"{receipt['archive_sha256']}  {stage.ARCHIVE}\n"
            )
            with self.assertRaises(OSError):
                stage.verify_candidate(directory, SOURCE, receipt['archive_sha256'])

    def test_production_index_without_isolation(self):
        stream, receipt = candidate({'index.html': b'<head></head>'})
        with self.assertRaises(ValueError):
            stage.verify_archive(stream, receipt)


if __name__ == '__main__':
    unittest.main()
