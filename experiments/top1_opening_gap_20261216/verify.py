"""Independent checks using decimal prices and the afternoon publication."""
import csv, json
from decimal import Decimal as D
from statistics import mean
from extract import ROOT,git
from replay import read,forecast,after_open
import sys

def rows(path):
    with (ROOT/path).open(encoding='utf8') as fp:
        return list(csv.DictReader(fp))

def check():
    panel=rows('panel.csv')
    keyed={(x['next_day'],x['code']):x for x in panel}
    late=rows('late_check.csv')
    assert len(panel)==len(keyed)==len(late)==22
    assert set(keyed)=={(x['date'],x['code']) for x in late}
    afternoon={}
    for x in late:
        y=keyed[x['date'],x['code']]
        if '--git' in sys.argv:
            path=x['commit']+':research/intraday_focus_snapshot.json'
            if path not in afternoon:
                afternoon[path]=json.loads(git('show',path))
            assert git('rev-parse',path)==x['blob']
            v=afternoon[path]['stocks'].get(('sh' if x['code'][0]=='6' else 'sz')+x['code'])
            if v:
                q=v['components']['tencent_quote']['data']
                assert v['core_gate']==x['core_gate'] and q['quote_at']==x['quote_at']
                assert q['open']==float(x['open']) and q['prev_close']==float(x['prev'])
            else:
                assert not x['open']
        if not x['open']:
            assert x['date']=='2026-12-08' and y['quote_check']=='daily_only'
            continue
        assert x['core_gate']=='CORE_VALID' and x['quote_at'].startswith(x['date'])
        assert D(x['open'])==D(y['open']) and D(x['prev'])==D(y['prev'])
    held=[x for x in panel if x['theme_state']=='持有' and x['core']=='1' and x['assessment']=='ASSESSED']
    assert held==[x for x in panel if x['state']=='持有']
    assert len(held)==13
    assert sorted(x['code'] for x in held if D(x['open'])>D(x['prev']))==['002979','600749','603883']
    result=json.loads((ROOT/'results.json').read_text())
    for group,items in [('all',panel),('hold',held)]:
        g=[D(x['open'])-D(x['prev']) for x in items]
        assert [result[group][k] for k in ('up','flat','down')]==[sum(z>0 for z in g),g.count(0),sum(z<0 for z in g)]
    raw=read('panel.csv')
    scores=rows('replay.csv')
    assert len(scores)==18 and sum(bool(x['original_error']) for x in scores)==13
    for s in scores:
        r=next(x for x in raw if x['code']==s['code'] and x['day']==s['day'])
        pool=[x for x in raw if x['next_day']<=r['day']]
        assert len(pool)==int(s['n_train'])
        altered={**r,'open':999,'low':0,'high':1000,'end':888,'gap':40}
        assert forecast(pool,r)==forecast(pool,altered)
        assert after_open(pool,r)==after_open(pool,{**r,'low':0,'high':1000,'end':888})
        for model in ['prior','sector','full']:
            probs=[float(s[model+'_'+k]) for k in ('down','flat','up')]
            assert min(probs)>0 and abs(sum(probs)-1)<1e-9
        if not r['low']:
            assert not s['full_center_error']
            continue
        for method in ('original','prior_center','full_center','pooled','open_pooled','after_open'):
            err=abs(float(s[method])-(r['open']+r['low'])/2)/r['atr']
            assert abs(err-float(s[method+'_error']))<1e-9
    print('PASS: 22 openings, 20 afternoon matches, 18 rolling forecasts, 13 full-session evaluations')

if __name__=='__main__':
    check()
