"use strict";
const byId = id => document.getElementById(id);
const modeInfo = {
  GovAgent_Full: ["GovAgent · 完整组", "向模型说明统计口径，再核对初稿。发现问题时最多修订一次。"],
  GovAgent_ContractOnly: ["仅工具反馈", "补充统计口径和报告要求，保留模型初稿。"],
  GovAgent_AuditOnly: ["仅答复审计", "把原始工具结果交给模型，再根据证据检查初稿。"],
  FreeAgent_Base: ["FreeAgent · 对照组", "同一组统计工具，直接返回工具结果，不启动答复审计。"]
};
const versionInfo = {"1.3":"开发版","1.2":"论文主实验","1.1":"云端实验"};
const icons = {
  small:"M12 2 4 5v6c0 5.5 4.5 9 8 11 3.5-2 8-5.5 8-11V5Z M8.7 12l2.3 2.3 4.7-5",
  compare:"M4 20V4M4 20h16M9 16v-5m5 5V5m5 11V8",
  series:"M3 17 9 10l5 4 7-9m-6 0h6v6",
  ambiguity:"M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 0 1 16 0Z M15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
  item:"M5 3h11l3 3v15H5Z M9 9h6m-6 4h6m-6 4h3"
};
const labels = {
  evaluate_region:"地区统计", compare_regions:"地区对比", region_series:"年度序列",region_change:"两期变化",
  school_item:"学校题项", evaluate_school:"学校统计", compare_schools:"学校对比",
  school_ranking:"学校排名",geographic_ranking:"地区排名",draw_chart:"绘制图表"
};
const fieldLabels = {
  answer_count:"作答数",school_count:"学校数",requested_school_count:"登记学校数",
  total_score:"得分",target_dimension_score:"目标维度得分",topic_score:"二级维度得分",
  score:"分数",target_value:"目标值",median_score:"中位数",raw_value:"原始值",
  normalized_score:"标准分",max_score:"最大值",min_score:"最小值"
};
let config, caseId="small", current, busy=false;
const node = (tag,text,style) => {
  const el=document.createElement(tag);
  if (text !== undefined) el.textContent=text;
  if (style) el.className=style;
  return el;
};
function selectTab(id) {
  for (const tab of document.querySelectorAll('[role="tab"]')) {
    const active=tab.getAttribute("aria-controls")===id;
    tab.setAttribute("aria-selected",String(active));
    tab.tabIndex=active?0:-1;
    byId(tab.getAttribute("aria-controls")).hidden=!active;
  }
}
function update() {
  if (!config || busy) return;
  current=null;
  byId("result").hidden=true;
  byId("message").hidden=true;
  byId("method").textContent=modeInfo[byId("mode").value][1];
  if (!config.live) {
    byId("question").value=config.cases[caseId][1];
    for (const button of byId("cases").children) button.setAttribute("aria-pressed",String(button.dataset.id===caseId));
  }
  byId("state").textContent=config.live?"请核对数据授权与模型费用":"已选示例 · 在本机计算";
  byId("submit").disabled=Boolean(config.live && (!byId("agree").checked || !byId("question").value.trim()));
}
function setBusy(value) {
  busy=value;
  for (const el of document.querySelectorAll("select,.case,#submit,#agree")) el.disabled=value;
  byId("question").readOnly=value || !config.live;
  byId("run").setAttribute("aria-busy", String(value));
  if(value) byId("state").textContent=config.live?"等待模型与统计工具…":"正在查询并检查报告…";
}
async function api(path,body) {
  const response=await fetch("/api/v1/local/session",{cache:"no-store"});
  if(!response.ok) throw new Error("本机会话未建立，请从本机地址重新打开。");
  const token=(await response.json()).csrf_token;
  const options={method:body?"POST":"GET",headers:{"x-teachereval-csrf":token},cache:"no-store"};
  if(body) {
    options.body=JSON.stringify(body);
    options.headers["Content-Type"]="application/json";
  }
  const result=await fetch(path,options);
  if(!result.ok) {
    if(result.status===409) throw new Error("已有任务运行中，请等待完成。");
    throw new Error("请求未完成，请检查本机服务和运行记录。");
  }
  return result.json();
}
function notify(text) {
  byId("message").hidden=false;
  byId("message").textContent=text;
}
function showAudit(data) {
  const area=byId("audit"), r=data.receipt;
  area.replaceChildren();
  if(data.draft && r.revisions) {
    const block=node("div",undefined,"block");
    block.append(node("h3","初稿"),node("p",data.draft));
    area.append(block);
  }
  if(!data.issues.length) {
    area.append(node("p",r.audit_final===null?"本次没有执行答复审计。":"初稿通过了当前版本的报告检查。"));
  }
  for(const issue of data.issues) {
    const row=node("div",undefined,"finding"),copy=node("div");
    const label=issue.code==="missing_r3_small_sample"?"小样本":issue.code==="missing_r3_reidentification_risk"?"披露风险":"报告检查";
    copy.append(node("p",issue.message),node("code",issue.code));
    row.append(node("span",label,"badge"),copy);
    area.append(row);
  }
  if(r.revisions) area.append(node("p", r.revision_selected?"已采纳修订，最终正文见上方报告。":"未采纳修订，请核对原始答复和报告检查。","notice"));
  if(r.audit_final===false) area.append(node("p","当前报告仍有未解决的检查项，交付前请人工复核。","notice"));
}
function showFacts({facts}) {
  const area=byId("facts");
  area.replaceChildren();
  if(!facts.length) return area.append(node("p","本次没有可展示的数值事实，请查看工具调用。"));
  const table=node("table"),head=table.createTHead().insertRow(),body=table.createTBody();
  for (const col of ["统计范围","年度","字段","数值","指标"]) head.append(node("th",col));
  for(const f of facts) {
    const row=body.insertRow();
    const field=fieldLabels[f.field]||f.field;
    for(const text of [f.entity||"—",f.year||"—",field,String(f.value)+" "+(f.unit||""),f.metric||"—"]) row.insertCell().textContent=text;
  }
  const box=node("div",undefined,"scroll");
  box.append(table);
  area.append(box,node("p","按工具返回顺序记录。字段可能包含同一数值的不同表述。","notice"));
}
function showTools({tools,receipt}) {
  const area=byId("tools");
  area.replaceChildren();
  if(!tools.length) area.append(node("p","本次未调用工具。"));
  tools.forEach((t,i)=>{
    const el=node("details");
    const title=(i+1)+"  ·  "+(labels[t.name]||t.name)+"  /  "+(t.success?"已执行":"未取得数值");
    el.append(node("summary",title),node("pre",JSON.stringify({tool:t.name,arguments:t.arguments,obligations:t.obligations},null,2)));
    if(t.metadata_missing) el.append(node("p","统计元数据不完整，请检查登记字典。"));
    el.open=i===0;
    area.append(el);
  });
  area.append(node("p","首轮请求 SHA-256 · "+(receipt.first_request_sha256||"无"),"notice"));
}
function render(data) {
  current=data;
  const r=data.receipt, error=["FAIL","NE"].includes(r.status);
  const state=byId("status");
  const outcomes={EXECUTED:"已生成",CLARIFY:"需要澄清",UNANSWERABLE:"无法作答",NE:"服务异常",FAIL:"执行失败"};
  state.textContent=error?outcomes[r.status]:r.audit_final===false?"待复核":r.status==="CLARIFY"?"需要澄清":r.audit_final===true?"审计通过":outcomes[r.status];
  state.className="pill"+(error||r.audit_final===false?" warn":r.audit_final===null?" neutral":"");
  byId("answer").textContent=data.answer||"本次没有形成报告，请检查本地记录。";
  const bar=byId("metrics");
  bar.replaceChildren();
  for(const [label,n] of [["工具调用",r.tool_calls+" 次"],["初稿检查",r.audit_before===null?"未执行":data.issues.length+" 项提醒"],["答复修订",r.revisions+" 次"],["模型 API",r.api_calls+" 次"]]) {
    const box=node("div",undefined,"metric");
    box.append(node("span",label),node("strong",n));
    bar.append(box);
  }
  byId("charts").replaceChildren();
  data.charts.forEach((base64,i)=>{
    const figure=node("figure"),img=node("img"), link=node("a","下载图表 PNG ↓");
    img.src="data:image/png;base64,"+base64;
    img.alt="统计图表 "+(i+1);
    link.href=img.src;
    link.download="GovAgent-"+data.id+"-"+(i+1)+".png";
    figure.append(img,link);
    byId("charts").append(figure);
  });
  showAudit(data);showFacts(data);showTools(data);
  selectTab("audit");
  byId("trace").textContent="v"+r.version+" · "+modeInfo[r.mode][0]+" · "+(config.live?"模型调用":"脚本规划");
  byId("state").textContent=error?"本次执行未完成":"已保存本地记录";
  if (r.transport_uncertain) notify("模型请求的完成状态未知。再次提交前请核对服务端记录。");
  else if (error) notify("未获得有效结果，请检查模型配置和本机的运行记录。");
  else if (data.tools.some(t=>t.metadata_missing)) notify("部分核验信息未能生成，请检查地区登记字典并人工复核。");
  byId("result").hidden=false;
}
async function run(event) {
  event?.preventDefault();
  if(!config || busy || (config.live && !byId("agree").checked)) return;
  update();
  const params={version:byId("version").value,mode:byId("mode").value};
  if(config.live) Object.assign(params,{question:byId("question").value.trim(),confirm_live:true});
  else params.case=caseId;
  setBusy(true);
  try {render(await api("/api/episodes",params));}
  catch(e) {
    byId("state").textContent="执行中断";
    notify(e.message+(config.live?" 请先核对服务端记录，避免重复调用。":""));
  } finally {
    setBusy(false);
    if(config.live) {byId("agree").checked=false;byId("submit").disabled=true;}
  }
}
function save(json) {
  if(!current)return;
  const {charts,...body}=current, r=body.receipt;
  const context=[r.version,modeInfo[r.mode][0],r.execution==="live"?"模型模式":"合成示例 · 脚本规划"].join(" · ");
  const report=["GovAgent · "+context,body.question,body.answer,
    "工具调用 "+r.tool_calls+" 次 · 修订 "+r.revisions+" 次",
    r.audit_final===null?"未执行答复审计":r.audit_final?"内置审计通过，发布前仍需人工复核。":"仍有检查项，请复核。"];
  const blob=new Blob([json?JSON.stringify(body,null,2):report.join("\n\n")+"\n"],{type:json?"application/json":"text/plain;charset=utf-8"});
  const link=node("a");
  link.href=URL.createObjectURL(blob);
  link.download="GovAgent-"+body.id+(json?".json":".txt");
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),5000);
}
async function init() {
  byId("openHelp").onclick=()=>byId("help").showModal();
  byId("closeHelp").onclick=()=>byId("help").close();
  byId("run").onsubmit=run;
  byId("download").onclick=()=>save(false);
  byId("json").onclick=()=>save(true);
  const tabs=Array.from(document.querySelectorAll('[role="tab"]'));
  tabs.forEach((tab,i)=>{
    tab.onclick=()=>selectTab(tab.getAttribute("aria-controls"));
    tab.onkeydown=e=>{
      if(!["ArrowRight","ArrowLeft"].includes(e.key)) return;
      e.preventDefault();
      const next=tabs[(i+(e.key==="ArrowLeft"?-1:1)+tabs.length)%tabs.length];
      next.focus();next.click();
    };
  });
  config=await api("/api/config");
  for(const v of [...config.versions].reverse()) byId("version").add(new Option("v"+v+" · "+versionInfo[v],v));
  byId("version").value=config.default_version;
  for(const m of Object.keys(modeInfo)) byId("mode").add(new Option(modeInfo[m][0],m));
  for (const id of ["mode","version"]) {byId(id).disabled=false;byId(id).onchange=update;}
  if(config.live) {
    byId("session").textContent="模型模式";
    byId("session").parentElement.classList.add("live");
    byId("kind").textContent=config.custom_data?"本机授权数据":"合成数据";
    byId("notice").textContent="模型利用登记的统计工具回答问题，每次提交独立运行。";
    byId("question").placeholder="请输入地区、年份和需要查询的指标…";
    byId("question").readOnly=false;
    byId("question").oninput=()=>{byId("agree").checked=false;update();};
    byId("consent").hidden=false;
    byId("agree").onchange=update;
  } else {
    byId("session").textContent="本机离线";
    byId("kind").textContent="虚构学校 · 脚本规划";
    byId("notice").textContent="示例使用本地合成数据，不调用外部模型。统计值由工具现场计算。";
    byId("samples").hidden=false;
    for(const [id,[label]] of Object.entries(config.cases)) {
      const button=node("button",undefined,"case");
      button.type="button";button.dataset.id=id;
      const icon=document.createElementNS("http://www.w3.org/2000/svg","svg");
      icon.setAttribute("viewBox","0 0 24 24");icon.setAttribute("aria-hidden","true");
      const path=document.createElementNS(icon.namespaceURI,"path");
      path.setAttribute("d",icons[id]);icon.append(path);
      button.append(icon,node("span",label));
      button.onclick=()=>{caseId=id;update();};
      byId("cases").append(button);
    }
  }
  update();
  if(!config.live) await run();
}
init().catch(e=>{byId("state").textContent="未连接";notify(e.message);});
