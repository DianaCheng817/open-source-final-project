const $=q=>document.querySelector(q),root=$('#root'),dlg=$('dialog')
const paths={home:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',list:'M5 3h14v18H5z M9 8h6 M9 12h6 M9 16h4',check:'M9 3h6v4H9z M8 5H4v16h16V5h-4 M8 14l3 3 5-6',flow:'M8 3h8v5H8z M2 16h8v5H2z M14 16h8v5h-8z M12 8v4 M6 16v-4h12v4',user:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M4 21v-2a8 6 0 0 1 16 0v2',lock:'M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3 M12 14v3',eye:'M2 12Q12 -3 22 12Q12 27 2 12Z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0',out:'M10 4H4v16h6 M9 12h12m-5-5 5 5-5 5',plus:'M12 5v14M5 12h14',down:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',coin:'M7 5l5 7 5-7M6 12h12M6 16h12M12 12v9',clock:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 3',chart:'M4 3v18h17M9 16v-5m5 5V6m5 10V9',arr:'M4 12h16m-6-6 6 6-6 6'}
const ic=k=>`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[k]}"/></svg>`
const logo='<div class="logo"><svg viewBox="0 0 44 44"><rect width="44" height="44" rx="13" fill="#14b8a6"/><path d="M8 31 18 11h7L15 31zm11 0 10-20h7L26 31z" fill="white"/><path d="M13 23h18" stroke="#fff" stroke-width="4"/></svg>衡途</div>'
const esc=v=>String(v??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;'),money=n=>'¥'+Number(n).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
let runs=[],r,page=0,tm
function toast(a){$('#notice').textContent=a;clearTimeout(tm);tm=setTimeout(()=>$('#notice').textContent='',3600)}
async function api(path,data={}){let resp=await fetch('/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}),val=await resp.json();if(!resp.ok){if(resp.status===401&&path!='login'&&path!='state')login();throw Error(val.error||'请求失败')}if(val.me){me=val.me;return val.runs}return val}
function login(){dlg.close();me=null;people=[];runs=[];r=null;page=0;root.innerHTML=`<div class="login"><section class="hero">${logo}<div><small>HENGTU　/　FREIGHT FINANCE</small><h1>运费对账管理系统</h1><p>核对每一笔运费，追溯每一项差异。</p></div></section><section class="entry"><form><h1>欢迎回来</h1><p>登录衡途，进入财务工作台</p><label for="user">账号</label><div class="field">${ic('user')}<input id="user" autocomplete="username" placeholder="请输入账号" required></div><label for="pw">密码</label><div class="field">${ic('lock')}<input type="password" id="pw" autocomplete="current-password" placeholder="请输入密码" required><button type="button" aria-label="显示或隐藏密码" onclick="let i=$('#pw');i.type=i.type=='text'?'password':'text'">${ic('eye')}</button></div><div class="access"><button type="button" onclick="signup()">注册账号</button><button type="button" onclick="signup(true)">忘记密码？</button></div><div id="message" class="safe"></div><div class="err" role="alert"></div><button class="primary">登 录　${ic('arr')}</button><div class="hint">第 11 组　/　财务管理平台</div></form></section></div>`
$('form').onsubmit=async e=>{e.preventDefault();try{load(await api('login',{user:$('#user').value.trim(),pw:$('#pw').value}))}catch(e){$('.err').textContent=e.message}}}
function load(a){runs=a;r=a[0];go(0)}
const nav=['对账总览','差异明细','人工复核','执行记录','历史批次','用户管理','结算审核'],icons=['home','list','check','flow','clock','user','coin'],names={intake:'受理与标准化',measurement:'计量核对',duplicate:'重复计费',price_check:'单价核对',merge:'汇合与结算建议'}
const btn=(name,fn,icon='',cl='link')=>`<button class="${cl}" type="button" onclick="${fn}">${icon?ic(icon):''}${name}</button>`
const tag=(a,w=false)=>`<span class="pill ${w?'warn':''}">${esc(a)}</span>`
function table(head,rows){rows=rows.map(row=>{let j=0;return row.replace(/<td(?=[ >])/g,()=>'<td data-name="'+head.split(' ')[j++]+'"')});return '<div class="wrap"><table><thead><tr>'+head.split(' ').map(x=>'<th>'+x+'</th>').join('')+'</tr></thead><tbody>'+ (rows.join('')||'<tr><td colspan="8" class="muted">暂无匹配记录</td></tr>')+'</tbody></table></div>'}
const diff=()=>r.draft.diffs, pending=()=>r.queue.length-Object.keys(r.reviews).length
function go(n){if(n===5&&me.role!=='admin')n=0;page=n;root.innerHTML=`<div class="shell"><aside>${logo}<button class="mobile" onclick="this.parentElement.classList.toggle('open')">菜单 ☰</button><small>工作空间</small>${nav.map((x,i)=>i===5&&me.role!=='admin'?'':btn(x,'go('+i+')',icons[i],n==i?'on':'')).join('')}<div class="spacer"></div><div class="account"><button onclick="account()" title="点击修改密码"><b>${esc(me.name[0])}</b>${roleNames[me.role]}</button>${btn('退出登录','logout()','out','')}</div></aside><div><header><label>当前批次　<select aria-label="当前批次" onchange="r=runs[this.value];go(page)">${runs.map((a,i)=>`<option value="${i}" ${r===a?'selected':''}>${esc(a.name)} · ${a.at}</option>`).join('')}</select></label><span class="muted">本地工作区　${tag('运行正常')}</span></header><main><div class="row"><div><h1>${nav[n]}</h1><p>${n===5?'仅系统管理员可操作':'更新于 '+r.at+'　/　结算建议草稿'}</p></div><div class="actions" style="${n===5?'display:none':''}">${btn('导出报告','exportFile()','down','outline')}${btn('新建对账','start()','plus','primary')}</div></div><div id="content"></div><p class="foot">仅供核对，金额以人工确认为准。系统不会自动扣款、开票或发送账单。</p></main></div></div>`
;[home,()=>listing(false),()=>listing(true),flow,historyView,members,decisions][n]();scrollTo(0,0)}
async function logout(){await api('logout');login()}
function home(){let groups=['price_check','measurement','duplicate'],counts=groups.map(k=>diff().filter(x=>x.source==k).length),colors=['#0c9687','#5085da','#e7a04b'],sums=groups.map(k=>diff().filter(x=>x.source==k&&x.amount_gap>0&&!x.route_to_human&&['reject_duplicate','reject_bill_line'].includes(x.disposition)).reduce((a,x)=>a+x.amount_gap,0)),len=diff().length||1,a=counts[0]*100/len,b=a+counts[1]*100/len
$('#content').innerHTML=`<div class="cards">${[['原始账单',r.count,'list'],['核对差异',diff().length,'chart'],['建议追回（元）',money(r.draft.recoverable_amount).slice(1),'coin'],['待复核',pending(),'clock']].map(([label,v,i])=>`<div class="box"><div class="row muted">${label}${ic(i)}</div><div class="num">${v}</div></div>`).join('')}</div>
<div class="charts"><div class="box"><h2>建议追回金额构成</h2>${groups.map((k,i)=>`<div class="bar"><div class="row">${names[k]}<b>${money(sums[i])}</b></div><i><u style="background:${colors[i]};width:${sums[i]*100/Math.max(1,...sums)}%"></u></i></div>`).join('')}</div>
<div class="box"><h2>差异分布</h2><div class="ringArea"><div class="ring" style="background:${diff().length?'conic-gradient('+colors[0]+' 0 '+a+'%,'+colors[1]+' '+a+'% '+b+'%,'+colors[2]+' '+b+'% 100%)':'#eff3f7'}"><div><b>${diff().length}</b><small>差异总数</small></div></div><div class="legend">${groups.map((k,i)=>`<div class="row"><span><i class="dot" style="background:${colors[i]}"></i>${names[k]}</span><b>${counts[i]}</b></div>`).join('')}</div></div></div></div>
<div class="box"><div class="row"><h2>待复核事项</h2>${btn('查看全部　›','go(2)')}</div>${queueTable(r.queue.map((x,i)=>i).filter(i=>!r.reviews[i]).slice(0,4))}</div>`}
const ref=x=>[x.waybill_no,x.bill_id].filter(Boolean).join(' / ')
function queueTable(indices){return table('运单 /账单 核对类型 复核原因 状态 操作'.replace(' /','/'),indices.map(i=>{let x=r.queue[i];return `<tr><td>${esc(ref(x))}</td><td>${names[x.source]}</td><td class="word">${esc(x.reason)}</td><td>${r.reviews[i]?tag('已复核'):tag('待复核',true)}</td><td>${btn(r.reviews[i]?'查看':'复核','review('+i+')')}</td></tr>`}))}
function listing(q){$('#content').innerHTML=`<div class="box"><div class="toolbar"><input id="search" placeholder="查找运单号、账单号或原因"><select id="filter"><option value="">全部类型</option>${['price_check','measurement','duplicate',...(q?['intake']:[])].map(k=>'<option value="'+k+'">'+names[k]+'</option>').join('')}</select>${q?'<select id="status"><option>全部状态</option><option>待复核</option><option>已复核</option></select>':''}</div><div id="rows"></div></div>`
function draw(){let data=q?r.queue:diff(),idx=data.map((x,i)=>i).filter(i=>{let x=data[i];return (!$('#filter').value||x.source==$('#filter').value)&&(!q||!$('#status').selectedIndex||$('#status').selectedIndex==(r.reviews[i]?2:1))&&[ref(x),x.detail,x.reason,r.reviews[i]?.note].join(' ').toLowerCase().includes($('#search').value.trim().toLowerCase())})
$('#rows').innerHTML=q?queueTable(idx):table('运单/账单 类型 核对依据 涉及差额 建议处理',idx.map(i=>{let x=data[i];return `<tr><td>${esc(ref(x))}</td><td>${names[x.source]}</td><td class="word">${esc(x.detail)}</td><td>${x.amount_gap==null?'—':money(x.amount_gap)}</td><td>${x.route_to_human?tag('转人工',true):tag(x.amount_gap>0?'建议追回':'核实少收')}</td></tr>`}))+'<p class="foot">转人工的涉及金额不计入建议追回额。缺字段记录单独列入人工复核。</p>'}
document.querySelectorAll('.toolbar>*').forEach(x=>x.oninput=draw);draw()}
function flow(){$('#content').innerHTML=`<div class="box"><h2>任务执行明细</h2><p>先受理，再并行核对单价、计量和重复收费，最后汇合。</p>${table('阶段 模块 负责人 耗时 尝试次数 状态',r.steps.map(x=>`<tr><td>${x.agent_id=='intake'?'01 受理':x.agent_id=='merge'?'03 汇合':'02 并行'}</td><td>${names[x.agent_id]}</td><td>${esc(x.owner)}</td><td>${x.duration_ms} ms</td><td>${x.attempts}</td><td>${tag(x.status)}</td></tr>`))}</div><br><div class="box"><h2>治理检查</h2>${r.guards.map(x=>'<article class="safe">✓　'+esc(x)+'</article>').join('')}</div>`}
function historyView(){$('#content').innerHTML='<div class="box">'+table('批次 运行时间 账单数 差异数 建议追回 待复核 操作',runs.map((x,i)=>`<tr><td>${esc(x.name)}</td><td>${x.at}</td><td>${x.count}</td><td>${x.draft.diff_count}</td><td>${money(x.draft.recoverable_amount)}</td><td>${x.queue.length-Object.keys(x.reviews).length}</td><td>${btn('打开','r=runs['+i+'];go(0)')}</td></tr>`))+'</div>'}
function modal(title,html,ok,fn){dlg.innerHTML=`<div class="row"><h2>${title}</h2><button aria-label="关闭" onclick="dlg.close()">✕</button></div><form>${html}<div class="err" role="alert"></div><button class="primary">${ok}</button></form>`;dlg.showModal();$('dialog form').onsubmit=async e=>{e.preventDefault();let b=$('dialog .primary');b.disabled=true;b.textContent='处理中…';try{await fn();dlg.close()}catch(e){$('dialog .err').textContent=e.message}finally{b.disabled=false;b.textContent=ok}}}
function start(){let keys=['carrier_bill','waybill_ledger','price_book'];modal('新建对账',`<label for="batch">批次名称</label><input id="batch" maxlength="48" placeholder="例如 12 月月结"><label>数据来源</label><select id="mode" onchange="$('#files').hidden=!this.selectedIndex"><option>使用示例账单</option><option>上传三张 CSV 表</option></select><div id="files" hidden><p>请使用 UTF-8 编码，每张表最多 3000 行。</p>${keys.map((k,i)=>`<label for="${k}">${['承运商账单','运单台账','合同报价表'][i]}<a href="/data/${k}.csv" download>下载模板</a></label><input type="file" id="${k}" accept=".csv">`).join('')}</div><p>计算结果保存在本机，不会覆盖已有批次。</p>`,'开始对账',async()=>{let files={},custom=$('#mode').selectedIndex;if(custom)for(let k of keys){let f=$('#'+k).files[0];if(!f||!f.name.toLowerCase().endsWith('.csv'))throw Error('请选择三张 CSV 表');files[k]=new TextDecoder('utf-8',{fatal:true}).decode(await f.arrayBuffer())}
load(await api('run',{files,name:$('#batch').value.trim()||(custom?'上传账单':'示例月结')}));toast('对账已完成，发现 '+diff().length+' 条差异')})}
function review(i){let x=r.queue[i],old=r.reviews[i];if(r.decision?.status==='approved'){modal('已通过审核','<p>'+esc(x.reason)+'</p><p>'+esc(old?.note)+'</p><p>'+esc(old?.user||'管理员')+'　'+esc(old?.date)+'</p>','关闭',async()=>{});return}modal('人工复核',`<p>${esc(ref(x))}　${names[x.source]}</p><p>${esc(x.reason)}</p><label for="note">复核意见</label><textarea id="note" rows="4" maxlength="500" required placeholder="填写核实结果或后续处理意见">${esc(old?.note)}</textarea><p>仅记录意见，不调整草稿金额或执行付款。</p>${old?'<small>'+esc(old.user||'管理员')+' 记录于 '+old.date+'</small>'+btn('恢复待复核','setReview('+i+',null)'):''}`,'保存复核意见',async()=>{let v=$('#note').value.trim();if(!v)throw Error('请填写复核意见');await setReview(i,v)})}
async function setReview(index,note){note=note||'';let id=r.id;runs=await api('review',{index,id,note});r=runs.find(a=>a.id==id);dlg.close();go(page);toast('复核状态已更新')}
let me
const roleNames={admin:'系统管理员',manager:'财务主管',finance:'财务人员'}
const statusNames={pending:'待审批',active:'正常',disabled:'已停用',rejected:'已拒绝'}
function signup(reset=false){
  const extra=reset?'<p>请联系管理员核实身份并领取 15 分钟内有效的一次性重置码。管理员本人忘记密码时，请按使用说明在本机恢复。</p>':'<p>提交申请后，由管理员核实身份并分配角色。审核通过后才可查看财务数据。</p><label for="real">姓名</label><input id="real" required maxlength="24" autocomplete="name" placeholder="请输入姓名">'
  modal(reset?'重置密码':'注册账号',extra+
    '<label for="uid">账号</label><input id="uid" required pattern="[A-Za-z0-9_]{3,24}" autocomplete="username" placeholder="3 至 24 位字母、数字或下划线">'+
    (reset?'<label for="code">重置码</label><input id="code" required autocomplete="one-time-code">':'')+
    '<label for="secret">设置密码</label><input type="password" id="secret" placeholder="8 至 128 位" minlength="8" maxlength="128" autocomplete="new-password" required><label for="verify">确认密码</label><input type="password" id="verify" minlength="8" maxlength="128" required autocomplete="new-password">',
    reset?'确认重置':'提交注册申请',async()=>{
      const pw=$('#secret').value,user=$('#uid').value.trim()
      if(pw!==$('#verify').value)throw Error('两次输入的密码不一致')
      await api(reset?'reset':'register',{user,pw,...(reset?{code:$('#code').value}:{name:$('#real').value})})
      $('#user').value=user
      $('#pw').value=''
      $('#message').textContent=reset?'密码已重置，请重新登录。':'申请已提交，请等待管理员审批后登录。'
      dlg.querySelector('form').reset()
    })
  $('#uid').value=$('#user').value
}
function account(){
  modal('我的账号','<p>'+esc(me.name)+'（'+esc(me.user)+'）　'+roleNames[me.role]+'</p><label for="old">当前密码</label><input id="old" type="password" required autocomplete="current-password"><label for="new">新密码</label><input id="new" type="password" required minlength="8" maxlength="128" autocomplete="new-password" placeholder="至少 8 位"><label for="repeat">确认新密码</label><input id="repeat" type="password" required autocomplete="new-password">','修改密码',async()=>{
    if($('#new').value!==$('#repeat').value)throw Error('两次密码不一致')
    await api('password',{old:$('#old').value,new:$('#new').value})
    toast('密码已更新，其他设备需重新登录')
  })
}
let people=[]
async function members(){
  $('#content').innerHTML='<div class="box">正在加载用户…</div>'
  try{
    const result=await api('users')
    if(page!==5||me?.role!=='admin')return
    people=result.users.sort((a,b)=>Number(b.status==='pending')-Number(a.status==='pending'))
    $('#content').innerHTML='<div class="box"><div class="row"><h2>成员与注册申请</h2>'+btn('刷新','members()')+'</div><p>核实申请人身份后再授权。待审批 '+people.filter(x=>x.status==='pending').length+' 人</p>'+
    table('姓名 账号 角色 申请时间 状态 操作',people.map((x,i)=>{
      const action=(title,key)=>btn(title,"manage("+i+",'"+key+"')")
      const options=x.user==='admin'?'内置账号':x.status==='active'?action('调整角色','role')+action('重置码','reset')+action('停用','disable'):x.status==='disabled'?action('启用','enable'):action('审批','approve')+(x.status==='pending'?action('拒绝','reject'):'')
      return '<tr><td>'+esc(x.name)+'</td><td>'+esc(x.user)+'</td><td>'+(['pending','rejected'].includes(x.status)?'待分配':roleNames[x.role])+'</td><td>'+esc(x.at)+'</td><td>'+tag(statusNames[x.status],x.status!=='active')+'</td><td>'+options+'</td></tr>'
    }))+'</div>'
  }catch(e){toast(e.message)}
}
function manage(i,action){
  const x=people[i],label={approve:'批准注册',reject:'拒绝申请',enable:'重新启用',disable:'停用账号',role:'调整角色',reset:'生成一次性重置码'}[action]
  const assign=['approve','role','enable'].includes(action)
  modal(label,'<p>'+esc(x.name)+'（'+esc(x.user)+'）</p>'+(assign?
    '<label for="role">分配角色</label><select id="role"><option value="finance">财务人员</option><option value="manager">财务主管</option></select><p>财务人员可对账和复核。财务主管还可审核结算建议。</p>':
    '<p>'+({reject:'该用户将无法登录，之后可重新审批。',disable:'立即注销该用户的全部会话，保留已有记录。',reset:'请先核对本人身份。重置码只显示一次，15 分钟内有效，生成新码会使旧码失效。'})[action]+'</p>'),label,async()=>{
      let result=await api('manage',{target:x.user,action,role:$('#role')?.value})
      if(result.code){
        setTimeout(()=>{
          dlg.innerHTML='<h2>一次性重置码</h2><p>请私下交给 '+esc(x.user)+'，请勿公开发送。用户可在登录页点击“忘记密码”设置新密码。</p><input aria-label="重置码" readonly value="'+esc(result.code)+'" onclick="this.select()"><button class="primary" onclick="dlg.close();dlg.innerHTML=\'\'">完成</button>'
          dlg.showModal()
        },0)
      }else{toast('账号状态已更新');members()}
    })
  if(assign)$('#role').value=x.role
}
function decisions(){
  const d=r.decision, approved=d?.status==='approved'
  const status=approved?'已通过':d?'已退回':'待审核'
  const tools=me.role==='finance'?'<small>由财务主管或管理员审核</small>':btn(approved?'退回重审':'审核结算建议','decision()','check','primary')
  const logs=(r.history||[]).slice().reverse().map(h=>'<article><b>'+esc(h.user)+'　'+(h.status==='approved'?'通过':'退回')+'</b>　'+esc(h.date)+'<p>'+esc(h.note)+'</p></article>').join('')
  $('#content').innerHTML='<div class="box"><div class="row"><h2>'+esc(r.name)+'　'+tag(status,!approved)+'</h2>'+tools+'</div><article><p>建议追回金额</p><div class="num">'+money(r.draft.recoverable_amount)+'</div></article><div class="row"><p>已完成 '+Object.keys(r.reviews).length+' / '+r.queue.length+' 项人工复核</p>'+btn('查看复核意见','go(2)')+'</div><p>全部复核完成后才可通过。审批仅记录意见，不会自动付款。</p></div><br><div class="box"><h2>审核历史</h2>'+(logs||'<p>当前批次还没有审核记录。</p>')+'</div>'
}
function decision(){
  const canPass=!pending()&&r.decision?.status!=='approved'
  modal('审核结算建议','<p>'+esc(r.name)+'　'+money(r.draft.recoverable_amount)+'</p><label>结论</label><select id="action">'+(canPass?'<option value="approved">通过建议</option>':'')+'<option value="returned">退回重审</option></select><label for="opinion">审核意见</label><textarea id="opinion" required maxlength="500" rows="4"></textarea>','确认提交',async()=>{
    const id=r.id
    runs=await api('decision',{id,action:$('#action').value,note:$('#opinion').value})
    r=runs.find(x=>x.id===id);go(6);toast('已记录审核意见')
  })
}


function exportFile(){modal('导出结算建议','<p>'+esc(r.name)+'</p><select id="format"><option>CSV 明细（Excel 打开）</option><option>JSON 完整报告</option></select><p>包含原始差异和复核意见，转人工的金额暂不计入建议追回。</p>','下载报告',()=>{let json=$('#format').selectedIndex,rows=[['批次',r.name,'建议追回',r.draft.recoverable_amount,'草稿'],['审核结论',r.decision?.status==='approved'?'通过':r.decision?'退回':'待审核',r.decision?.user,r.decision?.note,r.decision?.date],['运单/账单','类型','原因','涉及金额','处理'],...diff().map(x=>[ref(x),names[x.source],x.detail,x.amount_gap,x.route_to_human?'转人工':x.amount_gap>0?'建议追回':'核实少收']),[],['复核对象','类型','原因','复核意见','记录时间'],...r.queue.map((x,i)=>[ref(x),names[x.source],x.reason,r.reviews[i]?.note||'待复核',r.reviews[i]?.date])],str=json?JSON.stringify(r,null,2):'\ufeff'+rows.map(row=>row.map(v=>'"'+String(v??'').replace(/^([\s]*[=+@-])/,"'$1").replaceAll('"','""')+'"').join(',')).join('\r\n'),a=document.createElement('a');a.href=URL.createObjectURL(new Blob([str],{type:json?'application/json':'text/csv'}));a.download='衡途对账草稿-'+r.id+(json?'.json':'.csv');a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000)})}
api('state').then(load).catch(login)
