"""Exploratory, date-blocked replay. No network, order or production writes."""
import csv, json, math
from statistics import mean,median
from extract import ROOT,write

def read(path):
    with (ROOT/path).open(encoding='utf8') as f:
        rows=list(csv.DictReader(f))
    for row in rows:
        for k,v in row.items():
            if k not in 'day next_day name code industry theme episode theme_state assessment state quote_check top'.split():
                row[k]=float(v) if v else None
        row['gap']=round(100*(row['open']/row['prev']-1),10)
    return rows

def stats(group):
    g=[x['gap'] for x in group]
    return dict(n=len(g),days=len({x['day'] for x in group}),up=sum(x>0 for x in g),
                flat=g.count(0),down=sum(x<0 for x in g),above_03=sum(x>.3 for x in g),
                above_05=sum(x>.5 for x in g),mean_pct=mean(g),median_pct=median(g))

def label(r):
    return 0 if r['gap']<-.3 else 2 if r['gap']>.3 else 1

def vector(r):
    # Status and missing values are explicit. Never impute "pending" as "hold".
    a=r['relative']
    return [r['state']==s for s in ['持有','警戒','防御','待评估']]+[
        0 if a is None else math.tanh(a/3),
        0 if r['breadth'] is None else 2*r['breadth']-1,
        2*r['close_location']-1, math.tanh(r['breakout_atr']),r['higher_low'],
        math.tanh(r['flow5_pct']/5)]

def probabilities(train,r,k):
    # Fixed similarity kernel and Laplace smoothing. k=0 is prior frequencies.
    votes=[1.,1.,1.]
    for x in train:
        dist=sum((a-b)**2 for a,b in zip(vector(x)[:k],vector(r)[:k]))
        votes[label(x)]+=math.exp(-dist/2)
    return [v/sum(votes) for v in votes]

def forecast(train,r):
    assert all(x['day']<r['day'] and x['next_day']<=r['day'] for x in train)
    out={}
    for key,k in [('prior',0),('sector',6),('full',10)]:
        p=probabilities(train,r,k)
        out.update({key+'_'+s:v for s,v in zip(['down','flat','up'],p)})
    out['original']=(r['original_low']+r['original_high'])/2
    def location(x):
        return ((x['open']+x['low'])/2-x['prev'])/x['atr']
    out['pooled']=r['prev']+r['atr']*median(map(location,train))
    centers=[]
    for j in range(3):
        pool=[location(x) for x in train if label(x)==j]
        centers.append(median(pool or list(map(location,train))))
    for name in ['prior','full']:
        out[name+'_center']=r['prev']+r['atr']*sum(out[name+'_'+s]*z for s,z in zip(['down','flat','up'],centers))
    return out

def after_open(train,r):
    def drop(x):
        return (x['open']-x['low'])/x['atr']
    pool=[drop(x) for x in train if label(x)==label(r)]
    return r['open']-r['atr']*median(pool or list(map(drop,train)))/2

def evaluate(rows):
    days=sorted({x['day'] for x in rows})
    detail=[]
    for r in rows:
        train=[x for x in rows if x['day']<r['day'] and x['next_day']<=r['day'] and x['low'] is not None]
        if len({x['day'] for x in train})<2:
            continue
        features={k:v for k,v in r.items() if k not in ('open','high','low','end','gap','quote_check')}
        pred=forecast(train,features)
        pred['after_open']=after_open(train,r)
        pred['open_pooled']=r['open']-r['atr']*median((x['open']-x['low'])/x['atr'] for x in train)/2
        rec=dict(day=r['day'],code=r['code'],name=r['name'],state=r['state'],n_train=len(train),
                 gap=r['gap'],actual=['低','平','高'][label(r)],**pred)
        for name in ['prior','sector','full']:
            p=[pred[name+'_'+s] for s in ('down','flat','up')]
            rec[name+'_brier']=sum((v-int(label(r)==j))**2 for j,v in enumerate(p))
            rec[name+'_correct']=int(p.index(max(p))==label(r))
        for key in ['original','pooled','prior_center','full_center','open_pooled','after_open']:
            lo,hi=[pred[key]+z*r['atr'] for z in (-.375,.375)]
            if key=='original':
                assert abs(lo-r['original_low'])<1e-7 and abs(hi-r['original_high'])<1e-7
            rec[key+'_lo'],rec[key+'_hi']=lo,hi
            ok=r['low'] is not None
            rec[key+'_error']=abs((r['open']+r['low'])/2-pred[key])/r['atr'] if ok else None
            rec[key+'_overlap']=int(r['high']>=lo and r['low']<=hi) if ok else None
            rec[key+'_shift']=(pred[key]-pred['original'])/r['atr'] if ok else None
            rec[key+'_below']=int(r['end']<lo) if ok else None
            rec[key+'_covers_low']=int(lo<=r['low']<=hi) if ok else None
        detail.append(rec)
    write('replay.csv',detail)
    result={}
    for key in ['prior','sector','full']:
        result[key]=dict(n=len(detail),brier=mean(x[key+'_brier'] for x in detail),
                         correct=sum(x[key+'_correct'] for x in detail),
                         last_day_brier=mean(x[key+'_brier'] for x in detail if x['day']==days[-1]))
    for key in ['original','pooled','prior_center','full_center','open_pooled','after_open']:
        scored=[x for x in detail if x[key+'_error'] is not None]
        result[key+'_zone']=dict(n=len(scored),mae_atr=mean(x[key+'_error'] for x in scored),
            median_error_atr=median(x[key+'_error'] for x in scored),
            overlap=sum(x[key+'_overlap'] for x in scored),
            covers_low=sum(x[key+'_covers_low'] for x in scored),
            close_below=sum(x[key+'_below'] for x in scored),
            raised=sum(x[key+'_shift']>0 for x in scored),
            mean_shift_atr=mean(x[key+'_shift'] for x in scored),
            wins_vs_original=sum(x[key+'_error']<x['original_error'] for x in scored))
    return result

def run():
    rows=read('panel.csv')
    peers=read('peers.csv')
    held=[x for x in rows if x['state']=='持有']
    groups={'all':rows,'hold':held,'warning':[x for x in rows if x['state']=='警戒'],
        'defense':[x for x in rows if x['state']=='防御'],'pending':[x for x in rows if x['state']=='待评估'],
        'theme_hold':[x for x in rows if x['theme_state']=='持有'],
        'hold_without_max':[x for x in held if x!=max(held,key=lambda t:t['gap'])],
        'hold_formal_health':[x for x in held if x['day']>'2026-12-07'],
        'hold_before_last':[x for x in held if x['day']<max(y['day'] for y in rows)]}
    out={name:stats(v) for name,v in groups.items()}
    for key in ('day','episode','code'):
        out['hold_equal_'+key]=mean(mean(x['gap']>0 for x in held if x[key]==v) for v in sorted({x[key] for x in held}))
    pairs=[]
    for x in held:
        ps=[z for z in peers if z['top']==x['code'] and z['day']==x['day']]
        if ps:
            pairs.append(dict(day=x['day'],code=x['code'],top_up=int(x['gap']>0),peer_n=len(ps),
                         peer_rate=mean(z['gap']>0 for z in ps)))
    out['matched']=dict(n=len(pairs),peers=sum(x['peer_n'] for x in pairs),top_rate=mean(x['top_up'] for x in pairs),
                        peer_rate=mean(x['peer_rate'] for x in pairs))
    write('matched.csv',pairs)
    out['walk_forward']=evaluate(rows)
    (ROOT/'results.json').write_text(json.dumps(out,indent=2,ensure_ascii=False)+'\n',encoding='utf8')
    return out

if __name__=='__main__':
    run()
