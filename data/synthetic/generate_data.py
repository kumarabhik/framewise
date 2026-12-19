"""Generate entirely fictional Framewise development fixtures. Python 3 + numpy/pandas."""
from pathlib import Path
import numpy as np, pandas as pd, json, math
from datetime import datetime, timedelta, timezone
R = np.random.default_rng(20261219)
OUT=Path(__file__).resolve().parent
def pick(xs,p=None): return R.choice(xs,p=p).item()
def clamp(x,a,b): return max(a,min(b,x))
def band(w): return 'small' if w<=132 else ('medium' if w<=140 else 'large')
shapes=['rectangle','round','square','oval','cat_eye','aviator','geometric']
colours=['black','brown','clear','pink','blue','grey','gold','green','red','purple']
materials=['acetate','metal','TR90','mixed']
types=['full_rim','half_rim','rimless']
catalog=[]
def add(family,shape,colour,material,typ,width,a,dbl,temple,price):
    i=len(catalog)+1
    catalog.append(dict(frame_id=f'FW{i:04}',family_id=family,frame_name=f'Framewise {family} {colour.title()} {i}',shape=shape,colour=colour,material=material,frame_type=typ,frame_width_mm=width,lens_width_mm=a,bridge_mm=dbl,temple_length_mm=temple,size_band=band(width),price_inr=price,price_basis='frame_only',source='synthetic'))
# Two deliberately related medium-width demo frames. Width is independent of A+DBL.
add('DEMO01','rectangle','black','acetate','full_rim',139,54,18,145,1999)
add('DEMO01','rectangle','black','acetate','full_rim',136,49,18,145,2199)
add('DEMO01','rectangle','gold','acetate','full_rim',137,50,18,145,1899)
add('DEMO02','round','brown','metal','full_rim',130,47,19,140,1599)
add('DEMO02','round','brown','metal','full_rim',145,53,20,150,1699)
for f in range(1,251):
    shape=pick(shapes,[.27,.15,.18,.10,.11,.09,.10])
    colour=pick(colours,[.28,.19,.12,.07,.08,.08,.05,.05,.05,.03])
    material=pick(materials,[.40,.27,.25,.08])
    typ=pick(types,[.83,.12,.05]) if material=='metal' else 'full_rim'
    basew=int(clamp(round(R.normal(137,6)),122,152))
    basea=int(clamp(round((basew-18-12)/2+R.normal(0,1.7)),44,58))
    bridge=int(clamp(round(R.normal(18,2)),14,23))
    price=int(pick([799,999,1299,1499,1799,1999,2499,2999,3499,3999],[.05,.11,.13,.14,.12,.15,.12,.09,.06,.03]))
    for j in range(3):
        if len(catalog)==757: break
        # Variants often share style; different geometry and colour create useful near matches.
        dw=[0,-3,3][j]
        w=int(clamp(basew+dw,122,153))
        a=int(clamp(basea+[0,-2,2][j],43,59))
        b=int(clamp(bridge+int(R.integers(-1,2)),14,23))
        c=colour if j!=2 or R.random()<.60 else pick(colours)
        add(f'FAM{f:03}',shape,c,material,typ,w,a,b,int(pick([135,140,145,150,155])),int(max(599,price+pick([-200,0,0,200]))))
while len(catalog)<757:
 f=len(catalog);add(f'EX{f}','oval','grey','TR90','full_rim',137,51,17,145,1499)
cat=pd.DataFrame(catalog)
assert len(cat)==757
# Some missing optical data, not missing size band. No inventory field by design.
for c in ['lens_width_mm','bridge_mm','temple_length_mm']:
 ix=R.choice(np.arange(5,len(cat)),size=round(.018*len(cat)),replace=False);cat.loc[ix,c]=np.nan
cat.to_csv(OUT/'catalog.csv',index=False)
N=7000
shop=[]
latent=[]
for i in range(N):
    b=pick(['small','medium','large'],[.26,.51,.23])
    fw=int(R.integers(*{'small':(124,133),'medium':(133,141),'large':(141,150)}[b]))
    group=pick(['minus','plus','near_plano'],[.76,.13,.11])
    if group=='minus':
        strong=R.random()<.17
        base=-float(pick(np.arange(4.0,9.25,.25))) if strong else -float(pick(np.arange(.25,4,.25)))
    elif group=='plus': base=float(pick(np.arange(.25,4.25,.25)))
    else: base=float(pick([0.,.25,-.25]))
    od=round(base*4)/4; os=round(clamp(base+pick([-.75,-.5,-.25,0,0,.25,.5,.75]),-10,6)*4)/4
    cyl_od=-float(pick([0,.25,.5,.75,1,1.25,1.5,2,2.5],[.44,.10,.14,.10,.08,.04,.04,.04,.02]))
    cyl_os=-float(pick([0,.25,.5,.75,1,1.25,1.5,2,2.5],[.44,.10,.14,.10,.08,.04,.04,.04,.02]))
    axis_od=int(pick(list(range(5,181,5)))) if cyl_od else None
    axis_os=int(pick(list(range(5,181,5)))) if cyl_os else None
    pdtotal=int(clamp(round(R.normal({'small':59,'medium':63,'large':66}[b],2.5)),51,76))
    mono_od=round((pdtotal/2+pick([-1,-.5,0,.5,1]))*2)/2;mono_os=pdtotal-mono_od
    # Missing PD / index, asymmetric eyes are explicit. No names, real identities, race or gender.
    pd_known=R.random()>.08
    mono_known=pd_known and R.random()>.30
    idx=pick([1.5,1.6,1.67,1.74],[.66,.24,.08,.02]) if R.random()>.2 else None
    budget=int(pick([1500,2000,2500,3000,4000,5000],[.12,.24,.25,.20,.14,.05]))
    shop.append(dict(shopper_id=f'SYN{i+1:05}',face_size=b,face_width_mm=fw,sph_od=od,sph_os=os,cyl_od=cyl_od,cyl_os=cyl_os,axis_od=axis_od,axis_os=axis_os,pd_binocular_mm=pdtotal if pd_known else None,pd_od_mm=mono_od if mono_known else None,pd_os_mm=mono_os if mono_known else None,lens_index=idx,budget_inr=budget,source='synthetic'))
    latent.append((pick(shapes),pick(colours),pick(materials),pick(types),budget))
# explicit first profile for demo
shop[0].update(face_size='medium',face_width_mm=137,sph_od=-6.,sph_os=-6.,cyl_od=0.,cyl_os=0.,axis_od=None,axis_os=None,pd_binocular_mm=60,pd_od_mm=30,pd_os_mm=30,lens_index=1.5,budget_inr=2500)
latent[0]=('rectangle','black','acetate','full_rim',2500)
customers=pd.DataFrame(shop);customers.to_csv(OUT/'shoppers.csv',index=False)
# All shoppers have at least one purchase; repeats concentrated among some shoppers.
buyers=np.concatenate([np.arange(N), R.choice(N,10471-N,replace=True,p=(lambda w:w/w.sum())(R.lognormal(0,.9,N)))])
R.shuffle(buyers)
# More realistic popularity: catalogue long tail, correlated latent tastes and noisy purchases.
pop=R.normal(0,0.8,len(cat))
purchases=[]; histories={}; timestamps=sorted(R.integers(0,365*24*60,size=len(buyers)))
start=datetime(2025,12,1,tzinfo=timezone.utc)
for k,(i,minute) in enumerate(zip(buyers,timestamps)):
    u=shop[i];sh,co,ma,ty,bud=latent[i]
    valid=np.where(cat.size_band.values==u['face_size'])[0]
    # A small fraction of observed historic size violations: should score as misses, never waive hard rule.
    if R.random()<.025: valid=np.where(cat.size_band.values!=u['face_size'])[0]
    v=cat.iloc[valid]
    score=(pop[valid]+.85*(v['shape'].to_numpy()==sh)+.70*(v.colour.to_numpy()==co)+.48*(v.material.to_numpy()==ma)+.25*(v.frame_type.to_numpy()==ty)-.00065*np.maximum(0,v.price_inr.to_numpy()-bud)-.055*np.abs(v.frame_width_mm.to_numpy()-u['face_width_mm']))
    # Mild synthetic prescription/size association, NOT a clinical rule or real customer model.
    sph=abs(min(u['sph_od'],u['sph_os'],0))
    score-=.035*sph*np.maximum(0,np.nan_to_num(v.lens_width_mm.to_numpy(),nan=51)-49)
    prev=histories.get(i,[])
    if prev:
        last=cat.iloc[prev[-1]]
        score+=.35*(v['shape'].to_numpy()==last['shape'])+.28*(v.colour.to_numpy()==last.colour)
        score-=.45*np.isin(valid,prev)
    probs=np.exp(score-score.max());probs/=probs.sum()
    j=int(R.choice(valid,p=probs));histories.setdefault(i,[]).append(j)
    purchases.append(dict(purchase_id=f'P{k+1:05}',shopper_id=u['shopper_id'],frame_id=cat.iloc[j].frame_id,purchased_at=(start+timedelta(minutes=int(minute))).isoformat(),purchase_price_inr=int(cat.iloc[j].price_inr),size_band_match=bool(cat.iloc[j].size_band==u['face_size']),source='synthetic'))
p=pd.DataFrame(purchases)
# Group identical timestamps in same split: chronological with first 70/15/15 approximate cutoff.
cut1=p.purchased_at.iloc[int(.70*len(p))];cut2=p.purchased_at.iloc[int(.85*len(p))]
p['split']=np.where(p.purchased_at<cut1,'train',np.where(p.purchased_at<cut2,'validation','test'))
p.to_csv(OUT/'purchases.csv',index=False)
# Denormalized, descriptive join; target-side product columns are NOT query features.
joined=p.merge(customers,on='shopper_id',validate='many_to_one',suffixes=('','_shopper')).merge(cat,on='frame_id',validate='many_to_one',suffixes=('','_frame'))
joined.to_csv(OUT/'synthetic_eyewear_purchases.csv',index=False)
# Explicit regression scenarios, separate from training, use fixture IDs and fail-closed semantics.
tasks=[
('normal','top10','SYN00001','', '', 'eligible_unique_top10'),
('demo_swap','swap','SYN00001','FW0001','shape|colour|material|frame_type','FW0002_candidate_if_validated'),
('exclude_gold','edit','SYN00001','FW0001','gold nahi, 2500 tak','exclude_gold_price_le_2500'),
('keep_original','keep','SYN00001','FW0001','','original_selection_unchanged'),
('reserve_valid','reserve','SYN00001','FW0002','','pending_unchecked_stock'),
('reserve_oob','reserve','SYN00001','FW0004','','block_size_band'),
('reserve_other','reserve','SYN00002','FW0002','session_owner=SYN00001','block_ownership'),
('reserve_duplicate','reserve','SYN00001','FW0002','same_idempotency_key','no_duplicate'),
('unknown_stock','reserve','SYN00001','FW0001','','pending_not_confirmed'),
('missing_axis','rx','SYN00001','FW0001','cyl_od=-2;axis_od=null','human_review'),
('conflict_rx','rx','SYN00001','FW0001','sph_od=-6;sph_od=+6','ask_confirmation'),
('plus_power','swap','SYN00001','FW0001','sph_od=+3;sph_os=+3','abstain_minus_estimate'),
('mild_minus','swap','SYN00001','FW0001','sph_od=-0.5;sph_os=-0.5','no_1mm_alert_for_demo_pair'),
('missing_pd','swap','SYN00001','FW0001','pd_all=null','abstain'),
('asymmetric_pd','swap','SYN00001','FW0001','pd_od=28;pd_os=32','separate_eyes_or_review'),
('horizontal_meridian','swap','SYN00001','FW0001','sph_od=-4;cyl_od=-2;axis_od=90','horizontal_power_-6_if_approved'),
('slanted_axis','swap','SYN00001','FW0001','sph_od=-4;cyl_od=-2;axis_od=45','review_if_no_validated_method'),
('no_match','swap','SYN00001','FW0001','budget=1;locks=all','no_match_no_relax'),
('stale_revision','reserve','SYN00001','FW0002','expected_revision=old','reject_or_refetch'),
('unknown_sku','reserve','SYN00001','FW9999','','block_unknown_sku'),
]
pd.DataFrame(tasks,columns=['task_id','action','shopper_id','frame_id','input_override','expected']).to_csv(OUT/'shopper_tasks.csv',index=False)
# Estimate coverage on historical purchases, restricted spherical-equivalent shortcut NOT used; strictly supported spherical minus, same index, known PD.
# Synthetic counts, using horizontal only, exact locks. Unknown index defaults to 1.5 labelled assumption.
g=joined
strong=(customers[['sph_od','sph_os']].min(axis=1)<=-4)
repeat=p.groupby('shopper_id').size()
eligible=g[(g.sph_od<0)&(g.sph_os<0)&(g.cyl_od==0)&(g.cyl_os==0)&g.pd_binocular_mm.notna()&g.lens_width_mm.notna()&g.bridge_mm.notna()&g.size_band_match]
risky=0;swaps=0
for row in eligible.itertuples():
    power=max(abs(row.sph_od),abs(row.sph_os)); idx=row.lens_index if pd.notna(row.lens_index) else 1.5
    def est(a,b):
        # Symmetric binocular assumption applies only to missing monocular data or equal PD;
        # otherwise compare worst eye separately.
        pdhalf=[row.pd_binocular_mm/2]*2
        if pd.notna(row.pd_od_mm) and pd.notna(row.pd_os_mm): pdhalf=[row.pd_od_mm,row.pd_os_mm]
        powers=[abs(row.sph_od),abs(row.sph_os)]
        return np.array([powers[i]*(a/2+np.abs((a+b)/2-pdhalf[i]))**2/(2000*(idx-1)) for i in range(2)])
    orig=est(row.lens_width_mm,row.bridge_mm)
    if orig.max()<3:continue # arbitrary coverage screening, not warning threshold
    risky+=1
    c=cat[(cat.size_band==row.face_size)&(cat['shape']==row.shape)&(cat.colour==row.colour)&(cat.material==row.material)&(cat.frame_type==row.frame_type)&(cat.price_inr<=row.budget_inr)&(cat.frame_id!=row.frame_id)&cat.lens_width_mm.notna()&cat.bridge_mm.notna()]
    if len(c):
        alt=est(c.lens_width_mm.to_numpy(),c.bridge_mm.to_numpy())
        if np.any((alt<=orig[:,None]+1e-9).all(axis=0)&(orig.max()-alt.max(axis=0)>=1)): swaps+=1
summary=dict(seed=20261219,catalogue_rows=len(cat),shoppers=N,purchase_rows=len(p),repeat_buyers=int((repeat>1).sum()),first_purchase_only_shoppers=int((repeat==1).sum()),strong_minus_shoppers_screen_sph_le_minus4=int(strong.sum()),in_band_purchases=int(p.size_band_match.sum()),out_of_band_purchases=int((~p.size_band_match).sum()),split_counts=p.split.value_counts().to_dict(),purchase_rows_supported_spherical_minus=len(eligible),screened_purchase_rows_estimated_extra_edge_ge_3mm=risky,screened_rows_with_exact_style_locks_and_at_least_1mm_estimated_improvement=swaps,notes='Synthetic fixture counts, not real prevalence or clinically validated thresholds. Horizontal approximation, restricted sphere only; see README.')
(OUT/'summary.json').write_text(json.dumps(summary,indent=2))
assert len(p)==10471 and len(cat)==757 and p.purchase_id.is_unique and customers.shopper_id.is_unique and cat.frame_id.is_unique
assert p.frame_id.isin(cat.frame_id).all() and p.shopper_id.isin(customers.shopper_id).all()
print(json.dumps(summary,indent=2))
