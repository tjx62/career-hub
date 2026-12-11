import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import latex_render as lr  # noqa: E402

TPL = r"""
%%template name=test
\documentclass{article}
\pagestyle{empty}
\newcommand{\namestyle}[1]{\textbf{#1}}
\newcommand{\headline}[1]{#1}
\newcommand{\contactline}[1]{#1}
\newcommand{\cvheading}[1]{\textbf{#1}}
\newcommand{\cvdates}[1]{\textit{#1}}
\newcommand{\cvsub}[1]{\textit{#1}}
\begin{document}
\namestyle{%%NAME%%}

\headline{%%HEADLINE%%}

\contactline{%%CONTACT%%}

%%BODY%%
\end{document}
"""

MD = """# Jane Q Tester
**Cloud Security Engineer | AWS**
Remote \u00b7 jane@example.com \u00b7 555-1000

## Summary
Escaped chars: 100% & $5 {braces} \u2014 dash.

## Experience
### ExampleCo \u2014 Staff Security Engineer
**January 2024 \u2013 Present**
*Platform security program (owner):*
- Owned **multi-account** AWS IAM; cut findings 40%
"""


class TestEscape(unittest.TestCase):
    def test_esc_specials(self):
        self.assertEqual(lr.esc_text('100% & $5 {x}'), '100\\% \\& \\$5 \\{x\\}')
        self.assertEqual(lr.esc_text('a_b#c'), 'a\\_b\\#c')

    def test_esc_unicode(self):
        self.assertEqual(lr.esc_text('\u2014 \u00b7 \u2192'), '--- \\textperiodcentered{} ->')


class TestBuild(unittest.TestCase):
    def test_build_tex_structure(self):
        tex = lr.build_tex(MD.splitlines(), TPL)
        self.assertIn('\\namestyle{Jane Q Tester}', tex)
        self.assertIn('100\\% \\& \\$5 \\{brace\\}', tex.replace('braces', 'brace'))
        self.assertIn('---', tex)  # em-dash mapped
        self.assertIn('\\cvheading{ExampleCo --- Staff Security Engineer}', tex)
        self.assertIn('\\cvdates{January 2024 -- Present}', tex)
        self.assertIn('\\begin{itemize}', tex)
        self.assertIn('\\textbf{multi-account}', tex)
        self.assertIn('\\cvsub{', tex)  # italic sub-label lines map to cvsub
        self.assertIn('\\section{SUMMARY}', tex)  # titles arrive uppercased


@unittest.skipUnless(lr.find_engine(), 'no LaTeX engine on this machine')
class TestCompile(unittest.TestCase):
    def test_compile(self):
        with tempfile.TemporaryDirectory() as td:
            tpl = Path(td) / 'test.tex'
            tpl.write_text(TPL, encoding='utf-8')
            md = Path(td) / 'm.md'
            md.write_text(MD, encoding='utf-8')
            res = lr.render_md(md, tpl, Path(td))
            self.assertTrue(res['ok'], f'compile failed: {res}')
            self.assertTrue(res['pdf'].exists())
            self.assertEqual(res['pages'], 1)


if __name__ == '__main__':
    unittest.main()
