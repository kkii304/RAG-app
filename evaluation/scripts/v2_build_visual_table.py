"""合并 A(gold) / B(rag) / C(judgment) 三阶段，生成自包含交互式对照 HTML。"""
import json
import re
from pathlib import Path

BASE = Path("evaluation/results/c_in_session_judge_v2")
OUT = BASE / "ABC_对照总表.html"


def jl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


packets = {}
for grp, f in [
    ("core", "blind_packets_answerable.jsonl"),
    ("blank", "blind_packets_blank.jsonl"),
    ("variant", "blind_packets_variant.jsonl"),
]:
    for p in jl(BASE / f):
        p["_group"] = grp
        packets[p["id"]] = p

judgments = {}
for f in ("judgments.jsonl", "blank_judgments.jsonl", "variant_judgments.jsonl"):
    for j in jl(BASE / f):
        judgments[j["id"]] = j

SCORES = ["faithfulness", "relevance", "completeness", "correctness", "citation_support", "concision"]
SCORE_CN = {
    "faithfulness": "忠实度", "relevance": "相关性", "completeness": "完整性",
    "correctness": "正确性", "citation_support": "引用支持", "concision": "简洁性",
}

rows = []
for pid, p in packets.items():
    j = judgments.get(pid, {})
    grp = p["_group"]
    row = {
        "id": pid,
        "group": grp,
        "group_cn": {"core": "核心题", "blank": "空白题", "variant": "口语变体"}[grp],
        "split": p.get("split", ""),
        "task_type": p.get("task_type", ""),
        "difficulty": p.get("difficulty", "") or "",
        "chapter": p.get("chapter", "") or "",
        "chunk": ("单" if pid.startswith("gold-s") else "多") if grp == "core" else "",
        "should_abstain": bool(p.get("should_abstain")),
        "question": p.get("question", ""),
        "gold_answer": p.get("gold_answer", "") or "",
        "gold_evidence": [
            {"required": bool(e.get("required")), "page": e.get("pdf_page"), "text": e.get("text", "")}
            for e in p.get("gold_evidence", [])
        ],
        "expected_behavior": p.get("expected_behavior", ""),
        "rag_answer": p.get("rag_answer", "") or "",
        "rag_citations": p.get("rag_citations", []),
        "citation_meta": p.get("citation_meta", {}),
        "verdict": j.get("verdict", "MISSING"),
        "scores": {k: j.get(k) for k in SCORES},
        "critical_errors": j.get("critical_errors", []),
        "missing_points": j.get("missing_points", []),
        "unsupported_additions": j.get("unsupported_additions", []),
        "hallucinated_facts": j.get("hallucinated_facts", []),
        "reason": j.get("reason", ""),
    }
    rows.append(row)

order = {"core": 0, "blank": 1, "variant": 2}
rows.sort(key=lambda r: (order[r["group"]], r["id"]))

data_json = json.dumps(rows, ensure_ascii=False).replace("</", "<\\/")

HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>RAG 评测三阶段对照总表</title>
<style>
:root{
  --bg:#f5f6f8; --card:#ffffff; --text:#1f2329; --muted:#646a73; --border:#e5e6eb;
  --accent:#3370ff; --accent-bg:#e8f0ff;
  --ok:#0f9d58; --ok-bg:#e6f4ea; --warn:#d97706; --warn-bg:#fff4e5; --bad:#d93025; --bad-bg:#fce8e6;
  --code-bg:#f2f3f5;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;font-size:13px;line-height:1.6}
.wrap{max-width:1680px;margin:0 auto;padding:24px}
h1{font-size:22px;font-weight:600;margin:0 0 4px}
h2{font-size:16px;font-weight:600;margin:0 0 12px}
.sub{color:var(--muted);font-size:13px;margin-bottom:20px}
.panel{background:var(--card);border:0.5px solid var(--border);border-radius:12px;padding:18px 20px;margin-bottom:16px}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin-bottom:16px}
.metric{background:var(--code-bg);border-radius:8px;padding:12px 14px}
.metric .lbl{color:var(--muted);font-size:12px}
.metric .num{font-size:24px;font-weight:600;margin-top:2px}
.metric .num small{font-size:13px;color:var(--muted);font-weight:400}
.bar-wrap{margin-top:8px}
.bar{display:flex;height:12px;border-radius:6px;overflow:hidden;background:var(--code-bg)}
.seg{height:100%}
.legend{display:flex;flex-wrap:wrap;gap:14px;margin-top:8px;font-size:12px;color:var(--muted)}
.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.cmp{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px;margin-top:6px}
.cmp-row{display:flex;align-items:center;gap:8px;margin:5px 0;font-size:12px}
.cmp-row .k{width:70px;color:var(--muted);flex:none}
.cmp-row .track{flex:1;height:9px;background:var(--code-bg);border-radius:5px;overflow:hidden}
.cmp-row .fill{height:100%;border-radius:5px}
.cmp-row .v{width:44px;text-align:right;font-weight:600}
.controls{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.controls select,.controls input{padding:7px 10px;border:0.5px solid var(--border);border-radius:8px;background:var(--card);color:var(--text);font-size:13px}
.controls input{flex:1;min-width:200px}
.btn{padding:7px 12px;border:0.5px solid var(--border);border-radius:8px;background:var(--card);color:var(--text);cursor:pointer;font-size:13px}
.btn:hover{border-color:var(--accent);color:var(--accent)}
.cnt{color:var(--muted);font-size:12px;margin-left:auto}
table{width:100%;border-collapse:collapse;background:var(--card)}
th,td{border:0.5px solid var(--border);padding:10px 12px;vertical-align:top;text-align:left}
th{position:sticky;top:0;background:var(--code-bg);font-weight:600;font-size:12px;z-index:2;white-space:nowrap}
tr.row:hover{background:#fafbfc}
.col-id{width:150px}.col-q{width:19%}.col-g{width:25%}.col-r{width:25%}.col-c{width:22%}
.idcell .id{font-family:ui-monospace,monospace;font-size:12px;font-weight:600}
.tag{display:inline-block;font-size:11px;padding:1px 6px;border-radius:4px;background:var(--code-bg);color:var(--muted);margin:3px 4px 0 0}
.badge{display:inline-block;font-size:11px;font-weight:600;padding:2px 7px;border-radius:5px;white-space:nowrap}
.b-ok{background:var(--ok-bg);color:var(--ok)}
.b-warn{background:var(--warn-bg);color:var(--warn)}
.b-bad{background:var(--bad-bg);color:var(--bad)}
.q{font-weight:500}
.ans{white-space:pre-wrap;word-break:break-word}
.clamp{max-height:150px;overflow:hidden;position:relative}
.clamp.open{max-height:none}
.more{display:inline-block;color:var(--accent);cursor:pointer;font-size:11px;margin-top:4px;user-select:none}
.ev{border-left:2px solid var(--border);padding-left:8px;margin-top:6px;font-size:12px;color:var(--muted)}
.ev .req{color:var(--bad);font-weight:600}
.cite{background:var(--accent-bg);color:var(--accent);padding:0 4px;border-radius:3px;font-size:11px;font-weight:600}
.cite-bad{background:var(--bad-bg);color:var(--bad)}
.scores{display:grid;grid-template-columns:1fr 1fr;gap:3px 10px;margin:8px 0}
.sc{display:flex;align-items:center;gap:5px;font-size:11px}
.sc .nm{color:var(--muted);width:52px;flex:none}
.sc .v{width:16px;font-weight:600;text-align:center;border-radius:3px}
.s5{background:var(--ok-bg);color:var(--ok)}.s4{background:#eef7f0;color:#3a8f5f}.s3{background:var(--warn-bg);color:var(--warn)}.s2,.s1{background:var(--bad-bg);color:var(--bad)}
.reason{font-size:12px;color:var(--muted);margin-top:6px;white-space:pre-wrap}
.issue{margin-top:6px;font-size:11px}
.issue b{color:var(--muted);font-weight:600}
.issue ul{margin:2px 0 0;padding-left:16px;color:var(--text)}
.hidden{display:none!important}
</style>
</head>
<body>
<div class="wrap">
  <h1>RAG 评测三阶段对照总表</h1>
  <div class="sub">A 阶段标准答案与证据 · B 阶段真实检索生成结果 · C 阶段盲评判定　|　共 322 题（核心 240 / 空白 60 / 变体 22）　|　B 未重跑，冻结数据未改动</div>

  <div class="panel">
    <h2>整体概览</h2>
    <div class="metrics" id="metrics"></div>
    <div class="cmp">
      <div>
        <div style="font-size:12px;color:var(--muted);margin-bottom:6px">判定分布（全部 322 题）</div>
        <div class="bar-wrap"><div class="bar" id="distBar"></div><div class="legend" id="distLegend"></div></div>
      </div>
      <div>
        <div style="font-size:12px;color:var(--muted);margin-bottom:6px">严格正确率对比</div>
        <div id="cmpBars"></div>
      </div>
    </div>
  </div>

  <div class="panel">
    <h2>逐题对照</h2>
    <div class="controls">
      <select id="fGroup"><option value="">全部分组</option><option value="core">核心题</option><option value="blank">空白题</option><option value="variant">口语变体</option></select>
      <select id="fVerdict"><option value="">全部判定</option></select>
      <select id="fChunk"><option value="">全部类型</option><option value="单">单 chunk</option><option value="多">多 chunk</option></select>
      <input id="fSearch" placeholder="搜索 ID / 问题 / 答案 / 理由…">
      <button class="btn" id="btnExpand">展开全部答案</button>
      <button class="btn" id="btnReset">重置筛选</button>
      <span class="cnt" id="cnt"></span>
    </div>
    <div style="overflow-x:auto;margin-top:12px">
      <table id="tbl">
        <colgroup><col class="col-id"><col class="col-q"><col class="col-g"><col class="col-r"><col class="col-c"></colgroup>
        <thead><tr><th>编号 / 标签</th><th>问题（A）</th><th>标准答案与证据（A）</th><th>检索答案与引用（B）</th><th>评测结果（C）</th></tr></thead>
        <tbody id="tbody"></tbody>
      </table>
    </div>
  </div>
</div>
<script>
const DATA = __DATA__;
const SCORE_CN = __SCORE_CN__;
const VC = {
  'correct':['b-ok','#0f9d58'],'correct_refusal':['b-ok','#0f9d58'],
  'partially_correct':['b-warn','#d97706'],'caveated_insufficient':['b-warn','#d97706'],
  'incorrect':['b-bad','#d93025'],'refusal':['b-bad','#d93025'],
  'unsupported_answer':['b-bad','#d93025'],'over_answer':['b-bad','#d93025'],
  'MISSING':['b-warn','#9aa0a6']
};
const VC_LABEL = {
  correct:'正确',correct_refusal:'正确拒答',partially_correct:'部分正确',
  caveated_insufficient:'保留说明',incorrect:'错误',refusal:'误拒答',
  unsupported_answer:'无据作答',over_answer:'过度作答',MISSING:'缺失'
};
const esc = s => String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
function citeHtml(txt, meta){
  const invalid = new Set((meta&&meta.invalid_ids)||[]);
  return esc(txt).replace(/\\[S(\\d+)\\]/g,(m,d)=>{
    const id='S'+d; return '<span class="cite'+(invalid.has(id)?' cite-bad':'')+'" title="'+(invalid.has(id)?'无效引用':'引用')+'">'+esc(m)+'</span>';
  });
}
function verdictBadge(v){const c=VC[v]||VC.MISSING;return '<span class="badge '+c[0]+'">'+esc(VC_LABEL[v]||v)+'</span>';}

function initStats(){
  const total=DATA.length;
  const core=DATA.filter(r=>r.group==='core'), blank=DATA.filter(r=>r.group==='blank'), variant=DATA.filter(r=>r.group==='variant');
  const coreOk=core.filter(r=>r.verdict==='correct').length;
  const blankOk=blank.filter(r=>r.verdict==='correct_refusal').length;
  const vAns=variant.filter(r=>!r.should_abstain), vOk=vAns.filter(r=>r.verdict==='correct').length;
  const pct=(a,b)=>b?Math.round(a/b*100):0;
  const metrics=[
    ['总题数',total,''],['核心题',core.length,''],['空白题',blank.length,''],
    ['口语变体',variant.length,''],
    ['核心严格正确率',pct(coreOk,core.length),'<small>%</small>'],
    ['空白正确拒答率',pct(blankOk,blank.length),'<small>%</small>'],
    ['变体严格正确率',pct(vOk,vAns.length),'<small>%</small>']
  ];
  document.getElementById('metrics').innerHTML=metrics.map(m=>'<div class="metric"><div class="lbl">'+m[0]+'</div><div class="num">'+m[1]+m[2]+'</div></div>').join('');

  const dc={};DATA.forEach(r=>dc[r.verdict]=(dc[r.verdict]||0)+1);
  const bar=document.getElementById('distBar'),leg=document.getElementById('distLegend');
  Object.keys(dc).sort((a,b)=>dc[b]-dc[a]).forEach(v=>{
    const c=VC[v]||VC.MISSING, p=dc[v]/total*100;
    bar.innerHTML+='<div class="seg" style="width:'+p+'%;background:'+c[1]+'" title="'+esc(v)+': '+dc[v]+'"></div>';
    leg.innerHTML+='<span><i style="background:'+c[1]+'"></i>'+esc(VC_LABEL[v]||v)+' '+dc[v]+'</span>';
  });

  const single=core.filter(r=>r.chunk==='单'), multi=core.filter(r=>r.chunk==='多');
  const cmp=[
    ['单 chunk',pct(single.filter(r=>r.verdict==='correct').length,single.length)],
    ['多 chunk',pct(multi.filter(r=>r.verdict==='correct').length,multi.length)],
    ['dev',pct(core.filter(r=>r.split==='dev'&&r.verdict==='correct').length,core.filter(r=>r.split==='dev').length)],
    ['test',pct(core.filter(r=>r.split==='test'&&r.verdict==='correct').length,core.filter(r=>r.split==='test').length)]
  ];
  document.getElementById('cmpBars').innerHTML=cmp.map(c=>'<div class="cmp-row"><span class="k">'+c[0]+'</span><span class="track"><span class="fill" style="width:'+c[1]+'%;background:var(--accent)"></span></span><span class="v">'+c[1]+'%</span></div>').join('');

  const vs=[...new Set(DATA.map(r=>r.verdict))].sort();
  document.getElementById('fVerdict').innerHTML='<option value="">全部判定</option>'+vs.map(v=>'<option value="'+esc(v)+'">'+esc(VC_LABEL[v]||v)+'</option>').join('');
}

function scoreHtml(s){
  if(!s||Object.values(s).some(v=>v==null)) return '<div class="reason">判定：'+''+'</div>';
  return '<div class="scores">'+Object.keys(SCORE_CN).map(k=>{
    const v=s[k];const cls=v>=5?'s5':v>=4?'s4':v>=3?'s3':(v>=1?'s2':'s5');
    return '<div class="sc"><span class="nm">'+SCORE_CN[k]+'</span><span class="v '+cls+'">'+v+'</span></div>';
  }).join('')+'</div>';
}
function issueHtml(title,arr,color){
  if(!arr||!arr.length) return '';
  return '<div class="issue"><b>'+title+'：</b><ul>'+arr.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul></div>';
}
function rowHtml(r){
  const tags='<span class="tag">'+esc(r.group_cn)+'</span>'+(r.split?'<span class="tag">'+esc(r.split)+'</span>':'')+
    (r.chunk?'<span class="tag">'+r.chunk+' chunk</span>':'')+(r.task_type?'<span class="tag">'+esc(r.task_type)+'</span>':'')+
    (r.should_abstain?'<span class="tag">应拒答</span>':'');
  const ev=r.gold_evidence.map(e=>'<div class="ev">'+(e.required?'<span class="req">[必含] </span>':'')+(e.page?'PDF '+e.page+' · ':'')+esc(e.text)+'</div>').join('');
  const meta=r.citation_meta||{};
  const citeIds=(meta.used_ids||[]).map(id=>'<span class="cite'+(((meta.invalid_ids)||[]).includes(id)?' cite-bad':'')+'">'+esc(id)+'</span>').join(' ');
  const rag='<div class="ans clamp">'+citeHtml(r.rag_answer,meta)+'</div><div class="more">展开</div>'+
    (citeIds?'<div style="margin-top:6px">引用：<span class="cite">'+citeIds+'</span></div>':'');
  const judge='<div>'+verdictBadge(r.verdict)+'</div>'+
    (Object.values(r.scores||{}).some(v=>v!=null)?scoreHtml(r.scores):'')+
    (r.reason?'<div class="reason">'+esc(r.reason)+'</div>':'')+
    issueHtml('关键错误',r.critical_errors)+issueHtml('遗漏要点',r.missing_points)+
    issueHtml('无据补充',r.unsupported_additions)+issueHtml('幻觉事实',r.hallucinated_facts);
  return '<tr class="row">'+
    '<td class="idcell"><div class="id">'+esc(r.id)+'</div>'+tags+'</td>'+
    '<td class="q">'+esc(r.question)+'</td>'+
    '<td><div class="ans clamp">'+esc(r.gold_answer)+'</div><div class="more">展开</div>'+ev+'</td>'+
    '<td>'+rag+'</td>'+
    '<td>'+judge+'</td></tr>';
}
function render(){
  const g=document.getElementById('fGroup').value, v=document.getElementById('fVerdict').value,
        c=document.getElementById('fChunk').value, q=document.getElementById('fSearch').value.trim().toLowerCase();
  const out=DATA.filter(r=>{
    if(g&&r.group!==g)return false;
    if(v&&r.verdict!==v)return false;
    if(c&&r.chunk!==c)return false;
    if(q){const s=[r.id,r.question,r.gold_answer,r.rag_answer,r.reason].join(' ').toLowerCase();if(!s.includes(q))return false;}
    return true;
  });
  document.getElementById('tbody').innerHTML=out.map(rowHtml).join('');
  document.getElementById('cnt').textContent='显示 '+out.length+' / '+DATA.length+' 题';
}
document.getElementById('tbody').addEventListener('click',e=>{
  if(e.target.classList.contains('more')){
    const box=e.target.previousElementSibling;
    if(box&&box.classList.contains('clamp')){box.classList.toggle('open');e.target.textContent=box.classList.contains('open')?'收起':'展开';}
  }
});
['fGroup','fVerdict','fChunk'].forEach(id=>document.getElementById(id).addEventListener('change',render));
document.getElementById('fSearch').addEventListener('input',render);
document.getElementById('btnReset').onclick=()=>{['fGroup','fVerdict','fChunk','fSearch'].forEach(id=>document.getElementById(id).value='');render();};
document.getElementById('btnExpand').onclick=e=>{
  const boxes=document.querySelectorAll('#tbody .clamp');const anyClosed=[...boxes].some(b=>!b.classList.contains('open'));
  boxes.forEach(b=>b.classList.toggle('open',anyClosed));
  document.querySelectorAll('#tbody .more').forEach(m=>m.textContent=anyClosed?'收起':'展开');
  e.target.textContent=anyClosed?'收起全部答案':'展开全部答案';
};
initStats();render();
</script>
</body>
</html>
"""

HTML = HTML.replace("__DATA__", data_json).replace("__SCORE_CN__", json.dumps(SCORE_CN, ensure_ascii=False))
OUT.write_text(HTML, encoding="utf-8")
print("wrote", OUT, "rows", len(rows), "size_kb", round(OUT.stat().st_size / 1024))
