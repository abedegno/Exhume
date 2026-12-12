import unittest
from .test_archive import load


class LineTests(unittest.TestCase):
    def setUp(self):
        self.api=load('jvm_lines');self.assertIsNotNone(self.api,'Mechanical line recovery is missing')

    def test_probe_preserves_literals_and_semantic_deprecated_marker(self):
        source='/** @deprecated reason */\nclass Owned { String text = "//not a comment"; }\n'
        probe=self.api.probe_source(source)
        self.assertIn('/** @deprecated */ class',probe);self.assertIn('"//not a comment"',probe)
        self.assertNotIn('reason',probe)
        with self.assertRaises(ValueError):self.api.probe_source('class A { String x="\\u000a"; }')

    def test_project_uses_native_pc_intervals_without_editing_tokens(self):
        source='class A {\n int value() { return 7; }\n}\n'
        probe=self.api.probe_source(source);tokens=self.api.tokenize(source)
        target={t['line'] for t in tokens};self.assertEqual(target,{1,2,3})
        original={'m':{'code':['0: iconst_7','1: ireturn'],'lines':{0:2}}}
        built={'m':{'code':['0: iconst_7','1: ireturn'],'lines':{0:8}}}
        projected,_=self.api.project(source,original,built)
        self.assertEqual([t['text'] for t in self.api.tokenize(source)],[t['text'] for t in self.api.tokenize(projected)])
        broken={'m':{'code':['0: iconst_6'],'lines':{0:8}}}
        with self.assertRaises(ValueError):self.api.project(source,original,broken)

    def test_method_parser_keeps_switch_edges_and_literal_pool_like_text(self):
        text='''public class A
{
  public int value();
    Code:
       0: ldc #12                  // String #99 unchanged
       2: lookupswitch { // 1
                    -1: 20
               default: 24
          }
    LineNumberTable:
      line 7: 0
}
'''
        result=self.api.methods(text)['public int value();']
        self.assertIn('0: ldc # // String #99 unchanged',result['code']);self.assertIn('-1: 20',result['code']);self.assertIn('default: 24',result['code'])
        self.assertEqual(result['lines'],{0:7})

    def test_opt_in_loop_probe_keeps_later_token_coordinates(self):
        source='class A { void run() { for (int i=0;i<2;i++) { use(i); } } }'
        plain=self.api.probe_source(source);grouped=self.api.for_probe(source)
        self.assertIn('for ( int i = 0 ; i < 2 ; i ++ )',grouped)
        self.assertEqual(plain.splitlines().index('use'),grouped.splitlines().index('use'))

    def test_multiple_reports_preserve_independent_nested_class_anchors(self):
        report='Classfile A.class\n  this_class: #1 // p/A\n{\n  public p.A();\n       0: return\n    LineNumberTable:\n      line 3: 0\n}\n'
        nested=report.replace('p/A','p/A$Inner').replace('p.A()','p.A$Inner()')
        combined=self.api.reports([report,nested]);self.assertEqual(len(combined),2)
        with self.assertRaises(ValueError):self.api.reports([report,report])
