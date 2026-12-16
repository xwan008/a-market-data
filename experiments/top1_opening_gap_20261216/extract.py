"""Rebuild the small research panel from an unshallowed checkout."""
import csv, json, subprocess
from pathlib import Path
from functools import lru_cache

ROOT = Path(__file__).resolve().parent

def git(*args):
    return subprocess.check_output(['git',*args], cwd=ROOT).decode().strip()

@lru_cache(None)
def shard(base,prefix):
    return json.loads(git('show',f'{base}:data/history_shards/{prefix}.json'))['stocks']

def read(day):
    result={}
    for key,(path,sha) in day['files'].items():
        ref=day['morning' if key=='m' else 'formal']
        assert git('rev-parse',ref+':'+path)==sha, path
        result[key]=json.loads(git('show',ref+':'+path))
    return result

def unique(items):
    x,=items
    return x

def write(name,rows):
    with (ROOT/name).open('w',encoding='utf-8',newline='') as fp:
        w=csv.DictWriter(fp,fieldnames=list(rows[0]),lineterminator='\n')
        w.writeheader()
        w.writerows(rows)

def extract(manifest,reader=read,prices=shard):
    panel,peers=[],[]
    for day in manifest['days']:
        d,n=day['day'],day['next']
        data=reader(day)
        b,f,h,t,a,m=[data[k] for k in 'bfhtam']
        assert all(x['trade_date']==d for x in [b,f,h,t,a]) and m['trade_date']==n>d
        assert b['status']==f['status']=='COMPLETE' and f['mode']=='FORMAL'
        assert f['production_eligible'] and not b['shadow'] and b['source_run_id']==f['run_id']
        src=f['fresh_mainline_provenance']
        assert src['technical_rebuilt_at'][:10]==d
        assert b['source_formal_blob_sha']==day['files']['f'][1]
        assert src['company_research_admission_sha']==day['files']['a'][1]
        assert src['industry_handoff_sha']==day['files']['t'][1]
        assert sorted(x['code'] for x in f['eligible'])==sorted(x['code'] for x in b['items'])
        for x in b['items']:
            c,ic,name=x['code'],x['industry_code'],x['trend_name']
            signal=unique(s for s in t['signals'] if ic in s['industry_codes'])
            assert signal['trend_name']==name and signal['market_state']=='趋势确认'
            y=unique(s for s in h['latest'] if s['trend_name']==name)
            core=ic in y['confirmed_core_industry_codes']
            valid=core and y['status']=='ASSESSED'
            state=y['protection_status'] if valid else '待评估'
            metrics=y['metrics'] if valid else {}
            g=unique(v for v in a['industries'] if v['industry_code']==ic)
            fg=unique(v for v in a['fund_flow']['groups'] if v['industry_code']==ic)
            assert fg['status']=='VERIFIED' and c in g['selected_codes']
            fund=fg['stocks'][c]['daily'][-5:]
            assert len(fund)==5 and fund[-1]['date']==d and all(z['date']<=d for z in fund)
            flow=100*sum(z['main_net_cny'] for z in fund)/sum(z['amount_cny'] for z in fund)
            pred=x['prediction']
            close=pred['source_close']
            assert pred['as_of_date']==d and x['current_price']==close
            features=pred['source_features']
            symbol=('sh' if c.startswith('6') else 'sz')+c
            snap=m['stocks'].get(symbol)
            quote=None
            if snap:
                assert snap['core_gate']=='CORE_VALID' and m['baseline']['data']['buy_handoff_blob_sha']==day['files']['b'][1]
                quote=snap['components']['tencent_quote']['data']
                assert quote['symbol']==symbol and quote['quote_at'][:10]==n and quote['prev_close']==close
            high=low=end=None
            if n<=manifest['closed_through']:
                for code in g['selected_codes']:
                    bars=prices(manifest['base'],code[:4])[code]['history']
                    prev=unique(z for z in bars if z['date']==d)['close']
                    bar=unique(z for z in bars if z['date']==n)
                    assert prev==bar['prev_close'] and prev>0 and bar['low']<=bar['open']<=bar['high']
                    if code==c:
                        assert close==prev and (not quote or quote['open']==bar['open'])
                        op,high,low,end=(bar[k] for k in ['open','high','low','close'])
                    else:
                        peers.append(dict(day=d,top=c,code=code,prev=prev,open=bar['open']))
            else:
                assert quote is not None
                op=quote['open']
            panel.append(dict(day=d,next_day=n,code=c,name=x['company_name'],industry=ic,theme=name,
                episode=y['episode_id'],theme_state=y['protection_status'],core=int(core),assessment=y['status'],
                state=state,relative=metrics.get('relative_today_pp'),breadth=metrics.get('breadth_3d'),
                close_location=features[4],breakout_atr=features[8],higher_low=features[11],flow5_pct=flow,
                prev=close,atr=pred['source_atr'],original_low=pred['prediction_zone'][0],
                original_high=pred['prediction_zone'][1],open=op,high=high,low=low,end=end,
                quote_check=quote['quote_at'] if quote else 'daily_only'))
    assert len({(x['day'],x['code']) for x in panel})==len(panel)
    write('panel.csv',panel)
    write('peers.csv',peers)

if __name__=='__main__':
    extract(json.loads((ROOT/'manifest.json').read_text()))
