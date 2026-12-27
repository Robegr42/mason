import hashlib
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from mason.data import InventoryRequest, inventory, dispatch


class IngestionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def scan(self, **options):
        return {e.path: e for e in inventory(InventoryRequest(self.root, **options))}

    def test_hash_alias_order_and_originals(self):
        a = self.put('b.txt', b'hello\n')
        b = self.put('a.txt', b'hello\n')
        self.put('c.txt', b'different')
        first = self.scan()
        self.assertEqual(first, self.scan())
        self.assertEqual(list(first), ['a.txt', 'b.txt', 'c.txt'])
        self.assertEqual(first['a.txt'].sha256, hashlib.sha256(b'hello\n').hexdigest())
        self.assertEqual(first['b.txt'].state, 'alias')
        self.assertEqual(first['b.txt'].representative, 'a.txt')
        self.assertEqual(a.read_bytes(), b.read_bytes())
        self.assertEqual(first['c.txt'].state, 'admissible')

    def test_mismatch_symlink_and_quota(self):
        self.put('fake.txt', b'%PDF-1.7\n')
        self.put('big.txt', b'01234567890')
        with tempfile.TemporaryDirectory() as outside:
            Path(outside, 'secret').write_text('secret')
            os.symlink(Path(outside, 'secret'), self.root / 'external')
            result = self.scan(max_file_bytes=10)
        self.assertEqual(result['fake.txt'].diagnostics[0].code, 'FORMAT_MISMATCH')
        self.assertEqual(result['big.txt'].diagnostics[0].code, 'QUOTA_EXCEEDED')
        self.assertEqual(result['external'].diagnostics[0].code, 'SYMLINK_REJECTED')
        with self.assertRaises(ValueError):
            dispatch(result['fake.txt'], None, 'x', None)

    def test_zip_traversal_quota_and_xml(self):
        for filename, member, data in [('bad.zip', '../escape', b'x'),
                                        ('large.zip', 'large', b'x' * 1000),
                                        ('xml.zip', 'x.xml', b'<!DOCTYPE x [<!ENTITY e "a">]><x>&e;</x>')]:
            with zipfile.ZipFile(self.root / filename, 'w', zipfile.ZIP_DEFLATED) as z:
                z.writestr(member, data)
        self.put('bad.xml', b'<!DOCTYPE x SYSTEM "http://example.invalid/a"><x/>')
        result = self.scan(max_zip_uncompressed=100)
        self.assertEqual(result['bad.zip'].diagnostics[0].code, 'ZIP_UNSAFE_PATH')
        self.assertEqual(result['large.zip'].diagnostics[0].code, 'ZIP_SIZE_LIMIT')
        self.assertEqual(result['xml.zip'].diagnostics[0].code, 'XML_FORBIDDEN_DECLARATION')
        self.assertEqual(result['bad.xml'].diagnostics[0].code, 'XML_FORBIDDEN_DECLARATION')
        self.assertFalse((self.root.parent / 'escape').exists())

    def test_error_isolation_and_patterns(self):
        self.put('a.txt', b'a')
        self.put('b.txt', b'b')
        self.put('ignore.txt', b'x')
        real_open = os.open
        def guarded(path, *args, **kwargs):
            if path == 'a.txt':
                raise PermissionError('injected')
            return real_open(path, *args, **kwargs)
        with patch('mason.data.ingestion.scanner.os.open', side_effect=guarded):
            result = self.scan(exclude=('ignore.txt',))
        self.assertEqual(result['a.txt'].diagnostics[0].code, 'FILE_UNREADABLE')
        self.assertEqual(result['b.txt'].state, 'admissible')
        self.assertEqual(result['ignore.txt'].state, 'omitted')

    def test_zip_link_invalid_and_xml_depth(self):
        with zipfile.ZipFile(self.root / 'link.zip', 'w') as z:
            info = zipfile.ZipInfo('link')
            info.create_system = 3
            info.external_attr = (0o120777 << 16)
            z.writestr(info, 'outside')
        self.put('broken.zip', b'PK\x03\x04garbage')
        self.put('deep.xml', b'<a><b><c/></b></a>')
        result = self.scan(max_xml_depth=2)
        self.assertEqual(result['link.zip'].diagnostics[0].code, 'ZIP_UNSAFE_PATH')
        self.assertEqual(result['broken.zip'].diagnostics[0].code, 'ZIP_INVALID')
        self.assertEqual(result['deep.xml'].diagnostics[0].code, 'XML_DEPTH_LIMIT')

    def test_dispatch_and_rejected_files_never_reach_registry(self):
        from mason.contracts import SourceRecord
        from mason.data import Source
        from unittest.mock import Mock
        data = b'hello'
        self.put('a.txt', data)
        self.put('b.txt', data)
        self.put('wrong.pdf', data)
        entries = self.scan()
        source = Source(SourceRecord(project_id='p', source_id='s', source_revision='r', source_type='file', source_sha256=hashlib.sha256(data).hexdigest()), data)
        registry = Mock()
        delivery = dispatch(entries['a.txt'], registry, 'fake', source)
        self.assertEqual(delivery.state, 'sent')
        self.assertIs(delivery.result, registry.extract.return_value)
        registry.extract.assert_called_once_with('fake', 'text', source)
        registry.reset_mock()
        for name in ('b.txt', 'wrong.pdf'):
            with self.assertRaises(ValueError):
                dispatch(entries[name], registry, 'fake', source)
        registry.extract.assert_not_called()

    def test_changed_file_is_rejected(self):
        self.put('a.txt', b'hello')
        original_fstat = os.fstat
        calls = 0
        def changed(fd):
            nonlocal calls
            result = original_fstat(fd)
            calls += 1
            if calls == 2:
                values = list(result)
                values[6] += 1
                return os.stat_result(values)
            return result
        with patch('mason.data.ingestion.scanner.os.fstat', side_effect=changed):
            result = self.scan()
        self.assertEqual(result['a.txt'].diagnostics[0].code, 'FILE_CHANGED')

    def test_zip_entry_limit_and_xml_byte_limit(self):
        with zipfile.ZipFile(self.root / 'many.zip', 'w') as z:
            z.writestr('a', b'a')
            z.writestr('b', b'b')
        self.put('large.xml', b'<root>123456789</root>')
        result = self.scan(max_zip_entries=1, max_xml_bytes=10)
        self.assertEqual(result['many.zip'].diagnostics[0].code, 'ZIP_ENTRY_LIMIT')
        self.assertEqual(result['large.xml'].diagnostics[0].code, 'XML_SIZE_LIMIT')

    def test_disappearing_file_is_isolated(self):
        self.put('a.txt', b'a')
        self.put('b.txt', b'b')
        original_open = os.open
        def vanish(path, *args, **kwargs):
            if path == 'a.txt':
                raise FileNotFoundError('injected')
            return original_open(path, *args, **kwargs)
        with patch('mason.data.ingestion.scanner.os.open', side_effect=vanish):
            result = self.scan()
        self.assertEqual(result['a.txt'].diagnostics[0].code, 'FILE_DISAPPEARED')
        self.assertEqual(result['b.txt'].state, 'admissible')

    def test_text_candidates_with_bom_and_regional_bytes(self):
        text = 'Información pública y acción.\n'
        data = {
            'utf16le.txt': text.encode('utf-16-le'),
            'utf16be.txt': text.encode('utf-16-be'),
            'utf32le.txt': text.encode('utf-32-le'),
            'utf32be.txt': text.encode('utf-32-be'),
            'regional.txt': text.encode('cp1252'),
        }
        import codecs
        for name, bom in (('utf16le.txt', codecs.BOM_UTF16_LE), ('utf16be.txt', codecs.BOM_UTF16_BE),
                          ('utf32le.txt', codecs.BOM_UTF32_LE), ('utf32be.txt', codecs.BOM_UTF32_BE)):
            data[name] = bom + data[name]
        for name, content in data.items():
            self.put(name, content)
        result = self.scan()
        for name, content in data.items():
            with self.subTest(name=name):
                self.assertEqual(result[name].state, 'admissible')
                self.assertEqual(result[name].format, 'text')
                self.assertEqual(result[name].sha256, hashlib.sha256(content).hexdigest())

    def test_binary_nuls_and_invalid_bom_not_text(self):
        self.put('nul.txt', b'hello\x00world')
        self.put('broken.txt', b'\xff\xfeh')
        self.put('binary', b'hello\x00world')
        self.put('control.txt', 'hello\u0080world'.encode())
        self.put('wrong.pdf', 'Información pública'.encode('cp1252'))
        result = self.scan()
        self.assertEqual(result['nul.txt'].diagnostics[0].code, 'FORMAT_MISMATCH')
        self.assertEqual(result['broken.txt'].diagnostics[0].code, 'FORMAT_MISMATCH')
        self.assertEqual(result['binary'].diagnostics[0].code, 'FORMAT_UNKNOWN')
        self.assertEqual(result['control.txt'].diagnostics[0].code, 'FORMAT_MISMATCH')
        self.assertEqual(result['wrong.pdf'].diagnostics[0].code, 'FORMAT_MISMATCH')

    def test_total_quota(self):
        self.put('a.txt', b'1234')
        self.put('b.txt', b'5678')
        result = self.scan(max_total_bytes=5)
        self.assertEqual(result['a.txt'].state, 'admissible')
        self.assertEqual(result['b.txt'].diagnostics[0].code, 'QUOTA_EXCEEDED')


if __name__ == '__main__':
    unittest.main()
