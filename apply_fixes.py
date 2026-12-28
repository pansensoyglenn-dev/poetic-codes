import glob, os, re

UNIT = '''<!-- Poetic Codes -->
<ins class="adsbygoogle"
     style="display:block"
     data-ad-client="ca-pub-6428799122405621"
     data-ad-slot="6018018828"
     data-ad-format="auto"
     data-full-width-responsive="true"></ins>
<script>
     (adsbygoogle = window.adsbygoogle || []).push({});
</script>
'''

def rd(f): return open(f, encoding='utf-8', newline='').read()
def wr(f, s): open(f, 'w', encoding='utf-8', newline='').write(s)

for f in ['articles/mindanao-waterfalls-legends-donya-marangig-ship-tagbibinta-prince-tinuy-an.html',
          'articles/python-tuples-explained-50-practical-examples-from-basics-to-advanced.html',
          'articles/vico-leni-tandem.html']:
    s = rd(f)
    if 'data-ad-slot="6018018828"' not in s:
        i = s.rindex('</body>')
        wr(f, s[:i] + UNIT + s[i:])

# Share links only; the Disqus identifier stays, so existing comments are kept
for f in glob.glob('**/corruption-in-the-philippines-a-historical-and-modern-perspective.html', recursive=True):
    wr(f, re.sub(r'((?:text|title|subject|quote)=[^"&]*Philippines%3A)A%20', r'\1%20A%20', rd(f)))

os.remove(__file__)
