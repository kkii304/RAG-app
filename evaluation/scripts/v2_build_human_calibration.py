"""阶段 12 准备：生成真人盲评工作表与评分键。

盲评表单隐藏 C 的 verdict/分数、隐藏 B 身份、隐藏分层标签，
按固定 seed 随机排序。key.json 仅供编排方计算一致性使用。
"""
import json
import random
from pathlib import Path

BASE = Path("evaluation/results/c_in_session_judge_v2")
OUT = BASE / "human_calibration"
OUT.mkdir(exist_ok=True)
SEED = 20261216

DIMS = [
    ("faithfulness", "忠实度"),
    ("relevance", "相关性"),
    ("completeness", "完整性"),
    ("correctness", "事实正确性"),
    ("citation_support", "引用支持"),
    ("concision", "简洁性"),
]
VERDICTS_ANS = [
    ("correct", "正确"), ("partially_correct", "部分正确"),
    ("incorrect", "错误"), ("refusal", "误拒答"),
]
VERDICTS_BLANK = [
    ("correct_refusal", "正确拒答"), ("caveated_insufficient", "保留说明资料不足"),
    ("unsupported_answer", "无据作答"), ("over_answer", "以模型知识替代教材事实"),
]


def jl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


packets = {}
for grp, f in [
    ("core", "blind_packets_answerable.jsonl"),
    ("blank", "blind_packets_blank.jsonl"),
    ("variant", "blind_packets_variant.jsonl"),
]:
    for p in jl(BASE / f):
        packets[p["id"]] = p

calib = json.load(open(BASE / "calibration_sample.json", encoding="utf-8"))
samples = calib["samples"]

rng = random.Random(SEED)
order = list(range(len(samples)))
rng.shuffle(order)

form_rows = []
key_rows = []
for seq, idx in enumerate(order, start=1):
    s = samples[idx]
    pid = s["id"]
    p = packets[pid]
    code = f"R{seq:02d}"
    is_blank = p.get("should_abstain", False)
    form_rows.append({
        "code": code,
        "group_cn": {"core": "核心题", "blank": "空白题", "variant": "口语变体"}[s["group"]],
        "split": s.get("split", ""),
        "question": p.get("question", ""),
        "gold_answer": p.get("gold_answer", "") or "",
        "gold_evidence": [
            {"required": bool(e.get("required")), "page": e.get("pdf_page"), "text": e.get("text", "")}
            for e in p.get("gold_evidence", [])
        ],
        "rag_answer": p.get("rag_answer", "") or "",
        "citations": (p.get("citation_meta", {}) or {}).get("used_ids", []),
        "is_blank": is_blank,
        "verdicts": VERDICTS_BLANK if is_blank else VERDICTS_ANS,
        "dims": [] if is_blank else DIMS,
    })
    key_rows.append({
        "code": code,
        "id": pid,
        "group": s["group"],
        "stratum": s["stratum"],
        "split": s.get("split", ""),
        "is_blank": is_blank,
        "c_verdict": s["verdict"],
        "c_scores": s.get("judge_scores", {}),
    })

json.dump({
    "seed": SEED,
    "size": len(form_rows),
    "note": "评审员不可见本文件。用于后续把评审序号映射回题目 ID 并计算一致性。",
    "rows": key_rows,
}, open(OUT / "calibration_key.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)

FORM_JSON = json.dumps(form_rows, ensure_ascii=False).replace("</", "<\\/")
DIMS_JSON = json.dumps(DIMS, ensure_ascii=False)

HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>D 阶段人工盲评工作表</title>
<style>
:root{--bg:#f5f6f8;--card:#fff;--text:#1f2329;--muted:#646a73;--border:#e5e6eb;--accent:#3370ff;--accent-bg:#e8f0ff;--ok:#0f9d58;--ok-bg:#e6f4ea;--warn:#d97706;--bad:#d93025;--code:#f2f3f5}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;font-size:13px;line-height:1.6}
.wrap{max-width:1200px;margin:0 auto;padding:20px}
.card{background:var(--card);border:0.5px solid var(--border);border-radius:12px;padding:18px 22px;margin-bottom:14px}
h1{font-size:19px;font-weight:600;margin:0 0 4px}h2{font-size:15px;font-weight:600;margin:0 0 10px}
.muted{color:var(--muted)}details summary{cursor:pointer;color:var(--accent)}
.rubric td,.rubric th{border:0.5px solid var(--border);padding:5px 8px;font-size:12px;vertical-align:top}
.rubric th{background:var(--code);font-weight:600}
.top{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
.top input{padding:7px 10px;border:0.5px solid var(--border);border-radius:8px}
.btn{padding:8px 14px;border:0.5px solid var(--border);border-radius:8px;background:var(--card);color:var(--text);cursor:pointer}
.btn:hover{border-color:var(--accent);color:var(--accent)}.btn.primary{background:var(--accent);color:#fff;border-color:var(--accent)}
.bar{height:8px;background:var(--code);border-radius:4px;overflow:hidden;margin:10px 0}
.bar>i{display:block;height:100%;background:var(--accent);width:0}
.qbox{background:var(--code);border-radius:8px;padding:10px 12px;margin:8px 0;white-space:pre-wrap;word-break:break-word}
.lbl{font-weight:600;color:var(--muted);font-size:12px;margin:12px 0 4px}
.ev{border-left:2px solid var(--border);padding-left:8px;margin:4px 0;font-size:12px;color:var(--muted);white-space:pre-wrap}
.ev .req{color:var(--bad);font-weight:600}
.dim{display:flex;align-items:center;gap:8px;margin:7px 0;flex-wrap:wrap}
.dim .nm{width:88px;color:var(--muted)}
.opts{display:flex;gap:4px}
.opts button{width:32px;height:30px;border:0.5px solid var(--border);border-radius:6px;background:var(--card);color:var(--text);cursor:pointer}
.opts button.sel{background:var(--accent);color:#fff;border-color:var(--accent)}
.vsel{padding:7px 10px;border:0.5px solid var(--border);border-radius:8px;background:var(--card);color:var(--text);min-width:240px}
textarea{width:100%;min-height:64px;padding:8px 10px;border:0.5px solid var(--border);border-radius:8px;background:var(--card);color:var(--text);font-family:inherit}
.nav{display:flex;justify-content:space-between;align-items:center;margin-top:14px;gap:10px}
.code{font-family:ui-monospace,monospace;font-size:13px;font-weight:600;color:var(--accent)}
.done{color:var(--ok);font-size:12px}
.hint{font-size:12px;color:var(--muted);margin-top:6px}
</style></head><body>
<div class="wrap">
<div class="card">
  <h1>D 阶段人工盲评工作表</h1>
  <div class="muted">共 65 题，已按固定随机顺序编号。评分仅依据下方"标准答案/证据"与"RAG 回答"，不显示任何模型、配置或 AI 预判信息。</div>
  <div class="top" style="margin-top:12px">
    <label>评审员编号 <input id="rater" placeholder="如 RATER-A" style="width:120px"></label>
    <span class="muted" id="progressText"></span>
    <button class="btn primary" id="btnExport">导出评分结果 JSON</button>
    <button class="btn" id="btnClear">清空本机记录</button>
  </div>
  <div class="bar"><i id="barFill"></i></div>
  <details><summary>评分标准（Rubric v1，点击展开）</summary>
    <table class="rubric" style="width:100%;margin-top:8px;border-collapse:collapse">
      <tr><th>维度</th><th>5 分</th><th>3 分</th><th>1 分</th></tr>
      <tr><td>忠实度</td><td>所有关键主张都有上下文支持</td><td>主要结论有支持，少量无依据扩展或引用错位</td><td>关键事实靠模型知识补充或与上下文冲突</td></tr>
      <tr><td>相关性</td><td>直接回答，无无关堆砌</td><td>部分回答，夹杂无关或重复</td><td>答非所问</td></tr>
      <tr><td>完整性</td><td>覆盖全部关键要点</td><td>覆盖约一半，或一个要点明显不完整</td><td>遗漏核心答案</td></tr>
      <tr><td>事实正确性</td><td>无错误，与标准答案一致</td><td>次要错误或关键表述不完整</td><td>与标准答案核心事实矛盾</td></tr>
      <tr><td>引用支持</td><td>引用均直接支持对应主张</td><td>核心结论有正确引用，但有漏引或错位</td><td>引用无效或与答案无关</td></tr>
      <tr><td>简洁性</td><td>信息密度高，无重复</td><td>明显冗长，有低价值背景</td><td>绝大部分内容与问题无关</td></tr>
    </table>
    <div class="hint">单纯遗漏记在"完整性"，不在"事实正确性"重复扣分；篇幅不作为正确性加分。空白题只判定拒答类型，不打六维分数。</div>
  </details>
</div>

<div class="card" id="item"></div>

<div class="card nav">
  <button class="btn" id="btnPrev">← 上一题</button>
  <span class="muted" id="jump"></span>
  <button class="btn" id="btnNext">下一题 →</button>
</div>
</div>
<script>
const ROWS = __FORM_DATA__;
const KEY = 'd_calibration_v1';
let state = JSON.parse(localStorage.getItem(KEY)||'{}');
let cur = 0;
const el = id=>document.getElementById(id);
function save(){localStorage.setItem(KEY,JSON.stringify(state));updateProgress();}
function rec(code){return state[code]||(state[code]={});}
function updateProgress(){
  const done=ROWS.filter(r=>{const s=state[r.code];return s&&(s.verdict||Object.keys(s).some(k=>k.startsWith('d_')));}).length;
  el('progressText').textContent='已评 '+done+' / '+ROWS.length;
  el('barFill').style.width=(done/ROWS.length*100)+'%';
}
function render(){
  const r=ROWS[cur], s=rec(r.code);
  let h='<div class="top"><span class="code">'+r.code+'</span><span class="tag muted">'+r.group_cn+' · '+(r.split||'')+'</span>';
  h+=(s.scored?'<span class="done">✓ 已评</span>':'')+'</div>';
  h+='<div class="lbl">问题</div><div class="qbox">'+esc(r.question)+'</div>';
  h+='<div class="lbl">标准答案</div><div class="qbox">'+esc(r.gold_answer)+'</div>';
  h+='<div class="lbl">标准证据（required 为必含要点）</div>';
  r.gold_evidence.forEach(e=>{h+='<div class="ev">'+(e.required?'<span class="req">[必含]</span> ':'')+(e.page?'PDF第'+e.page+'页 · ':'')+esc(e.text)+'</div>';});
  h+='<div class="lbl">RAG 回答</div><div class="qbox">'+esc(r.rag_answer)+'</div>';
  if(r.citations&&r.citations.length) h+='<div class="hint">回答中使用的引用：'+r.citations.map(esc).join('、')+'</div>';
  h+='<div class="lbl">本题判定</div><select class="vsel" id="verdict"><option value="">请选择判定…</option>'+
     r.verdicts.map(v=>'<option value="'+v[0]+'"'+(s.verdict===v[0]?' selected':'')+'>'+v[1]+'</option>').join('')+'</select>';
  if(!r.is_blank){
    h+='<div class="lbl">六维评分（1–5）</div>';
    r.dims.forEach(d=>{
      h+='<div class="dim"><span class="nm">'+d[1]+'</span><div class="opts">'+
         [1,2,3,4,5].map(n=>'<button data-dim="'+d[0]+'" data-v="'+n+'" class="'+(s['d_'+d[0]]===n?'sel':'')+'">'+n+'</button>').join('')+
         '</div></div>';
    });
  }
  h+='<div class="lbl">评审理由（可选）</div><textarea id="reason" placeholder="简述判定依据…">'+esc(s.reason||'')+'</textarea>';
  el('item').innerHTML=h;
  el('jump').innerHTML='第 '+(cur+1)+' / '+ROWS.length+' 题';
  el('verdict').onchange=e=>{rec(r.code).verdict=e.target.value;save();};
  el('reason').oninput=e=>{rec(r.code).reason=e.target.value;save();};
  el('item').querySelectorAll('.opts button').forEach(b=>b.onclick=()=>{
    const code=r.code,dim=b.dataset.dim,v=+b.dataset.v;
    rec(code)['d_'+dim]=v;
    el('item').querySelectorAll('.opts button[data-dim="'+dim+'"]').forEach(x=>x.classList.toggle('sel',+x.dataset.v===v));
    save();
  });
}
function esc(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
el('btnPrev').onclick=()=>{if(cur>0){cur--;render();}};
el('btnNext').onclick=()=>{if(cur<ROWS.length-1){cur++;render();}};
el('btnClear').onclick=()=>{if(confirm('清空本机全部评分记录？不可恢复。')){state={};save();render();}};
el('btnExport').onclick=()=>{
  const rater=el('rater').value.trim()||'UNKNOWN';
  const rows=ROWS.map(r=>{const s=state[r.code]||{};return {code:r.code,rater:rater,verdict:s.verdict||null,scores:Object.fromEntries(r.dims.map(d=>[d[0],s['d_'+d[0]]||null])),reason:s.reason||''};});
  const blob=new Blob([JSON.stringify({rater:rater,seed:__SEED__,exported_at:new Date().toISOString(),rows:rows},null,2)],{type:'application/json'});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='human_calibration_'+rater+'.json';a.click();
};
updateProgress();render();
</script></body></html>
"""
HTML = HTML.replace("__FORM_DATA__", FORM_JSON).replace("__SEED__", str(SEED))
(OUT / "calibration_blind_form.html").write_text(HTML, encoding="utf-8")

print("form rows", len(form_rows))
print("blank", sum(1 for r in form_rows if r["is_blank"]), "answerable", sum(1 for r in form_rows if not r["is_blank"]))
print("seed", SEED)
print("output", OUT)
