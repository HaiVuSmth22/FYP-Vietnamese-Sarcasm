"""Rebuild the private annotation snapshot from the reviewed source files."""
import csv, json, hashlib, unicodedata, re, argparse
from pathlib import Path
from collections import Counter
from openpyxl import load_workbook

def readcsv(p):
    with p.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))
def sheet(p,name):
    w=load_workbook(p,read_only=True)
    it=w[name].values
    cols=next(it)
    result=[dict(zip(cols,r)) for r in it if r[0]]
    w.close()
    return result
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def textkey(t):
    return unicodedata.normalize("NFKC"," ".join(t.split())).casefold()
def rank(stage,x):
    return hashlib.sha256(("v1|42|"+stage+"|"+x["comment_id"]).encode()).hexdigest()
def write(name,rows):
    with (out/name).open("x",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
parser=argparse.ArgumentParser()
for arg in ["main","review","new","decisions","report","out"]:
    parser.add_argument("--"+arg,type=Path,required=True)
args=parser.parse_args()
out=args.out
out.mkdir(parents=True,exist_ok=True)
j=json.loads(args.report.read_text(encoding="utf-8-sig"))
assert sha(args.main)==j["inputs_sha256"]["main"] and sha(args.review)==j["manual_workbook_sha256"]
assert sha(args.new)==j["candidates_sha256"]
base=readcsv(args.main)
main=sheet(args.review,"Main_Review")
res=sheet(args.review,"Reserve_Review")
supp=readcsv(args.new)
reviews=sheet(args.decisions,"Supplementary_Review")
assert (len(base),len(main),len(res),len(supp),len(reviews))==(2500,352,93,300,300)
def byid(rows):
    ans={r["comment_id"]:r for r in rows}
    assert len(ans)==len(rows) and all(ans)
    return ans
src=byid(base+res+supp)
checks=byid(main+res+reviews)
for cid,v in checks.items():
    for k in ["text","topic","video_link"]:
        assert src[cid][k].replace("\r\n","\n").replace("\r","\n")==v[k].replace('_x000D_',chr(13)).replace("\r\n","\n").replace("\r","\n") or (v["qc_decision"]=="Remove" and k=="text" and textkey(src[cid][k])==textkey(v[k]))
assert set(byid(main))<=set(byid(base)) and set(byid(supp))==set(byid(reviews))
assert Counter(x['qc_decision'] for x in reviews)=={'Keep':181,'Remove':119}
assert Counter(x['qc_decision'] for x in main)=={'Keep':128,'Remove':224}
assert Counter(x['qc_decision'] for x in res)=={'Keep':90,'Remove':2,None:1}
counters={base[i-2]['comment_id'] for i in j['retained_view_update_review_rows']}
assert len(counters)==16 and all(re.fullmatch(r'\d+k rồi ngon',src[c]['text']) for c in counters)
prior=[x for x in base+res if checks.get(x['comment_id'],{}).get('qc_decision','Pass') in ('Pass','Keep') and x['comment_id'] not in counters]
assert len(prior)==2350
keeps=[x for x in supp if checks[x['comment_id']]['qc_decision']=='Keep']
counts=Counter(x['topic'] for x in keeps)
n=2500-len(prior)
quota={k:n*v//len(keeps) for k,v in counts.items()}
for k in sorted(counts,key=lambda k:(-(n*counts[k]%len(keeps)),k))[:n-sum(quota.values())]:
    quota[k]+=1
chosen=[]
for k,b in quota.items():
    chosen.extend(sorted([x for x in keeps if x['topic']==k],key=lambda x:rank('select',x))[:b])
selected=sorted(prior+chosen,key=lambda x:rank('order',x))
assert len(selected)==len(byid(selected))==len({textkey(x['text']) for x in selected})==2500
records=[]
for i,x in enumerate(selected):
    link=x['video_link']
    assert re.fullmatch(r'https://www\.youtube\.com/watch\?v=[A-Za-z0-9_-]{11}',link) and x['text'].strip()
    vid=link.split('=')[-1]
    assert x.get('video_id',vid)==vid
    records.append(dict(ID=f'M{i+1:04d}',batch=1+i//250,comment_id=x['comment_id'],text=x['text'],video_id=vid,video_link=link,topic=x['topic']))
vids=Counter(x['video_id'] for x in records)
assert max(vids.values())<=120
write('main_dataset_2500.csv',records)
ids={x['comment_id']:x['ID'] for x in records}
log=[]
for origin,rows in [('main',base),('reserve',res),('supplementary',supp)]:
    for i,x in enumerate(rows,2):
        c=x['comment_id']
        decision=checks.get(c,{}).get('qc_decision','Unflagged') or 'Blank'
        status='selected' if c in ids else 'counter_set_aside' if c in counters else 'unused_approved' if decision=='Keep' else 'excluded_blank' if decision=='Blank' else 'removed'
        log.append(dict(comment_id=c,source=origin,source_row=i,review_decision=decision,selection=status,ID=ids.get(c,'')))
write('qc_decision_log.csv',log)
write('unused_approved.csv',[{k:x[k] for k in ['comment_id','text','video_link','topic']} for x in keeps if x['comment_id'] not in ids])
summary=dict(records=len(records),videos=len(vids),topics=Counter(r['topic'] for r in records),counts_by_video=vids,selection_by_origin=Counter(t['source'] for t in log if t['ID']),disposition=Counter(t['selection'] for t in log),supplementary_quota=quota,pilot_overlap='pending verification',inputs={k:sha(v) for k,v in vars(args).items() if k!='out'},dataset_sha256=sha(out/'main_dataset_2500.csv'))
with (out/'dataset_summary.json').open('x') as f:json.dump(summary,f,indent=2)
print(summary['topics'],summary['disposition'],summary['selection_by_origin'],max(vids.values()),len(vids))
