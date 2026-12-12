from pathlib import Path
import importlib.util,json,struct,tempfile,unittest,zlib,sys
HERE=Path(__file__).resolve().parents[1];sys.path.insert(0,str(HERE/'tools'))
from .synthetic import tag,movie,action,sprite,exports,sample


def load(name):
    path=HERE/'tools'/(''+name+'.py')
    if not path.exists():return None
    spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);sys.modules[name]=module;spec.loader.exec_module(module);return module


class AssetsTests(unittest.TestCase):
    def setUp(self):
        self.api=load('assets');self.assertIsNotNone(self.api,'AVM1 asset linker is missing')
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.path=Path(self.temp.name)/'assets'

    def test_round_trip_preserves_passive_bytes_and_exact_file(self):
        for compression in ['FWS','CWS']:
            with self.subTest(compression=compression):
                original=sample(compression=compression);directory=self.path/compression
                layout=self.api.extract(original,directory)
                self.assertNotIn('original',json.dumps(layout))
                self.assertNotIn(action().hex(),json.dumps(layout))
                output,proof=self.api.compose(layout,directory,sample(compression=compression))
                self.assertEqual(output,original);self.assertEqual(len(proof['code_fields']),2)
                self.assertTrue(proof['all_code_from_publisher_output'])

    def test_equal_actions_are_independently_editable_and_character_ids_may_differ(self):
        original=sample();layout=self.api.extract(original,self.path)
        output,proof=self.api.compose(layout,self.path,sample(second='changed',ids=(70,80)))
        self.assertNotEqual(output,original);self.assertEqual(output,sample(second='changed'))
        self.assertEqual(len({r['publisher_section'] for r in proof['code_fields']}),2)

    def test_changed_code_grows_beyond_short_tag_envelope(self):
        layout=self.api.extract(sample(),self.path);changed='new'*80
        output,_=self.api.compose(layout,self.path,sample(second=changed))
        self.assertEqual(output,sample(second=changed))

    def test_all_supported_executable_containers_come_from_publisher(self):
        def full(value,identifier):
            code=action(value);tail=b'\0\0'+struct.pack('<I',1)+struct.pack('<II',1,len(code))+code+bytes(4)
            button=struct.pack('<HBH',identifier,0,3)+b'\0'+code
            return movie([exports([(identifier,'Widget')]),tag(59,struct.pack('<H',identifier)+code),
                          tag(34,button),tag(26,b'\x80\x01\0'+tail),tag(12,code),tag(1)])
        layout=self.api.extract(full('old',5),self.path)
        output,proof=self.api.compose(layout,self.path,full('new',50))
        self.assertEqual(output,full('new',5));self.assertEqual(len(proof['code_fields']),4)

    def test_nested_executable_tag_cannot_be_smuggled_as_opaque_data(self):
        for code in [7,57,70,82,87]:
            with self.subTest(code=code),self.assertRaises(ValueError):
                self.api.extract(movie([sprite(1,[tag(code,b'opaque')]),tag(1)]),self.path/str(code))

    def test_missing_extra_or_ambiguous_binding_is_rejected(self):
        layout=self.api.extract(sample(),self.path)
        for data in [movie([tag(1)]),sample()+b'junk',movie([exports([(7,'First'),(8,'First')]),sprite(7,[tag(12,action())]),sprite(8,[tag(12,action())]),tag(1)])]:
            with self.assertRaises(ValueError):self.api.compose(layout,self.path,data)

    def test_tampered_or_symlinked_asset_cannot_supply_code(self):
        layout=self.api.extract(sample(),self.path);path=next(self.path.iterdir());path.write_bytes(tag(12,action('smuggled')))
        with self.assertRaises(ValueError):self.api.compose(layout,self.path,sample())


    def test_measured_swf8_font_name_metadata_is_preserved_as_passive(self):
        original=movie([tag(88,b'\x01\0Font\0Copyright\0'),tag(12,action()),tag(1)])
        layout=self.api.extract(original,self.path)
        output,_=self.api.compose(layout,self.path,original)
        self.assertEqual(output,original)


    def test_layout_cannot_alias_two_distinct_actions_to_one_publisher_field(self):
        layout=self.api.extract(sample(),self.path)
        bindings=self.api.code_bindings(layout['tags']);second=next(k for k in bindings if 'Second' in k)
        for node in bindings.values():node['slot']['binding']=second
        one=movie([exports([(8,'Second')]),sprite(8,[tag(12,action()),tag(1)]),tag(1)])
        with self.assertRaisesRegex(ValueError,'binding'):self.api.compose(layout,self.path,one)

    def test_symlink_asset_rejected_even_when_content_matches(self):
        layout=self.api.extract(sample(),self.path);path=next(self.path.iterdir());raw=path.read_bytes();outside=self.path.parent/'outside';outside.write_bytes(raw);path.unlink();path.symlink_to(outside)
        with self.assertRaises(ValueError):self.api.compose(layout,self.path,sample())

    def test_tag87_binary_data_and_actionscript3_attributes_are_rejected(self):
        for rows in [[tag(87,b'\0'*8),tag(1)],[tag(69,struct.pack('<I',8)),tag(1)]]:
            with self.assertRaises(ValueError):self.api.extract(movie(rows),self.path/'bad')


class ReaderTests(unittest.TestCase):
    def test_bounded_swf8_reader_rejects_bad_sizes_versions_compression_and_end(self):
        api=load('swf8');self.assertIsNotNone(api,'SWF8 reader is missing')
        good=sample();bad=[b'',good[:3]+b'\x09'+good[4:],b'ZWS'+good[3:],good+b'trailing',good[:-2]]
        bad.append(b'CWS\x08'+struct.pack('<I',0xffffffff)+zlib.compress(bytes(1000)))
        bad.append(b'CWS\x08'+struct.pack('<I',9)+zlib.compress(bytes(1000)))
        for value in bad:
            with self.subTest(value=value[:8]),self.assertRaises(ValueError):api.read_swf(value)
        self.assertEqual(api.read_swf(sample(compression='CWS'))['version'],8)
