import re,subprocess,os

def rd(f): return open(f,encoding='utf-8',newline='').read()
def wr(f,s): open(f,'w',encoding='utf-8',newline='').write(s)
def files(pat):
    return subprocess.run(['git','grep','-il',pat,'--','*.html','*.json'],capture_output=True,text=True).stdout.split('\n')[:-1]
LOADER='<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-6428799122405621"\n     crossorigin="anonymous"></script>\n'
UNIT='''<!-- Poetic Codes -->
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
BLOCK=re.compile(r'<!-- adcash:start -->.*?<!-- adcash:end -->\r?\n?',re.S)
for f in [f for f in files('aclib') if f.endswith('.html')]:
    if f=='portal.html': continue
    s=open(f,encoding='utf-8',newline='').read()
    s=BLOCK.sub('' if 'adsbygoogle.js' in s else LOADER,s,count=1)
    s=BLOCK.sub('',s)
    if f not in ('index.html','article-head.html') and 'data-ad-slot="6018018828"' not in s:
        i=s.rfind('</body>'); i=len(s) if i<0 else i
        s=s[:i]+UNIT+s[i:]
    open(f,'w',encoding='utf-8',newline='').write(s)

s=rd('app.js')
a=s.index('function mountHomeAd'); b=s.index('function unmountHomeAd')
wr('app.js',s[:a]+s[a:b].replace('${ADSENSE_SLOT_TOP}','6018018828')+s[b:])

p=rd('portal.html')
if '// ---- Adcash Autotag' in p:
    a=p.index('// ---- Adcash Autotag'); m=re.compile(r'function addAdcash\(html\) \{.*?\n\}',re.S).search(p,a)
    new='''// ---- AdSense: added to every page this portal publishes ----
function addAdsense(html) {
  const loader = '<scr' + 'ipt async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-6428799122405621" crossorigin="anonymous"></scr' + 'ipt>\\n';
  const unit = '<!' + '-- Poetic Codes -->\\n'
    + '<ins class="adsbygoogle" style="display:block" data-ad-client="ca-pub-6428799122405621" data-ad-slot="6018018828" data-ad-format="auto" data-full-width-responsive="true"></ins>\\n'
    + '<scr' + 'ipt>(adsbygoogle = window.adsbygoogle || []).push({});</scr' + 'ipt>\\n';
  let out = html.replace(/<!-- adcash:start -->[\\s\\S]*?<!-- adcash:end -->\\n?/g, '');
  if (!/adsbygoogle\\.js/i.test(out)) {
    out = /<\\/head>/i.test(out) ? out.replace(/<\\/head>/i, function (m) { return loader + m; }) : loader + out;
  }
  if (out.indexOf('data-ad-slot="6018018828"') === -1) {
    const i = out.lastIndexOf('</body>');
    out = i === -1 ? out + unit : out.slice(0, i) + unit + out.slice(i);
  }
  return out;
}'''
    p=p[:a]+new+p[m.end():]
    p=p.replace('addAdcash(','addAdsense(').replace('function addAdsense(html) {','function addAdsense(html) {',1)
    wr('portal.html',p)

# Earlier fixes
for f in files('Philippines:A'):
    wr(f,rd(f).replace('Philippines:A Historical','Philippines: A Historical'))
s=rd('index.html')
s=re.sub(r'(<meta content=")https://poetic-codes\.pages\.dev/(" id="(?:og|twitter)-url-meta")',r'\1https://poetic-codes.vercel.app/\2',s)
s=s.replace('"url": "https://poetic-codes.pages.dev/",','"url": "https://poetic-codes.vercel.app/",')
wr('index.html',s)
s=rd('api/articles.js')
wr('api/articles.js',s.replace('const isAuthorized = adminKey === process.env.ADMIN_KEY;','const isAuthorized = Boolean(process.env.ADMIN_KEY) && adminKey === process.env.ADMIN_KEY;'))
if os.path.exists('inject_adcash.py'): os.remove('inject_adcash.py')
