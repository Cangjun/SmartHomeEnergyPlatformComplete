const adminEntry = location.pathname === '/admin';
const tokenKey = adminEntry ? 'smartHomeAdminToken' : 'smartHomeResidentToken';
const state = {token:localStorage.getItem(tokenKey)||'',admin:adminEntry,page:'overview',view:0};
const userPages = [['overview','Overview'],['devices','Devices'],['energy','Energy'],['bills','Bills'],['scenes','Scenes'],['alerts','Alerts'],['settings','Settings']];
const adminPages = [['adminOverview','Overview'],['adminUsers','Users and homes'],['adminDevices','Device maintenance'],['adminScenes','Scene templates'],['adminConfig','Alerts and tariff'],['adminBills','Monthly bills'],['adminLogs','System logs']];

async function api(url, options={}) {
  const headers = {'Content-Type':'application/json', ...options.headers};
  if (state.token) headers.Authorization = 'Bearer ' + state.token;
  if (!state.admin && state.homeId) headers['X-Home-Id'] = String(state.homeId);
  const response = await fetch(url,{...options,headers});
  const data = await response.json();
  if (!response.ok) throw Error(data.error || 'Request failed');
  return data;
}
const esc = value => String(value ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

function showNotice(message='') {
  notice.textContent = message || (state.maintenance && !state.admin ? 'Maintenance mode is active. You can view data while changes are paused.' : '');
  notice.classList.toggle('hide',!notice.textContent);
}

function renderNav() {
  const pages = state.admin ? adminPages : userPages;
  nav.innerHTML = pages.map(([key,label])=>`<button class="${state.page===key?'active':''}" onclick="go('${key}')">${label}</button>`).join('');
  appTop.className = 'top ' + (state.admin ? 'adminbar' : '');
}

function openRegister() {
  loginerr.textContent='';
  loginnote.textContent='';
  signInForm.classList.add('hide');
  registerForm.classList.remove('hide');
}
function showSignIn() {
  regerr.textContent='';
  registerForm.classList.add('hide');
  signInForm.classList.remove('hide');
}
async function login() {
  loginnote.textContent='';
  try {
    const result=await api('/api/login',{method:'POST',body:JSON.stringify({account:account.value,password:password.value,admin:state.admin})});
    localStorage.setItem(tokenKey,result.token);
    location.reload();
  } catch(error) { loginerr.textContent=error.message; }
}
async function registerAccount() {
  regerr.textContent='';
  const name=regname.value.trim();
  const phone=regphone.value.trim();
  const email=regemail.value.trim();
  const password=regpassword.value;
  if (!name || name.length>120) return failRegister('Display name must contain 1 to 120 characters');
  if (!/^\d{11}$/.test(phone)) return failRegister('Enter an 11-digit phone number');
  if (email && (email.length>254 || !email.includes('@'))) return failRegister('Enter a valid email address');
  if (password.length<6 || password.length>72) return failRegister('Password must contain 6 to 72 characters');
  if (password!==regconfirm.value) return failRegister('Passwords do not match');
  try {
    await api('/api/register',{method:'POST',body:JSON.stringify({display_name:name,phone,email,password})});
    account.value=phone;
    const loginPassword=document.getElementById('password');
    loginPassword.value='';
    showSignIn();
    loginPassword.focus();
    loginnote.textContent='Account created. Sign in with '+phone+'. This account has no home yet.';
  } catch(error) { failRegister(error.message); }
}
function failRegister(message) { regerr.textContent=message; }

async function logout() {
  try {
    await api('/api/logout',{method:'POST'});
    localStorage.removeItem(tokenKey);
    location.reload();
  } catch(error) { showNotice(error.message); }
}

async function loadSite() {
  const site=await api('/api/site');
  state.maintenance=site.maintenance_mode;
  brand.textContent=site.site_name;
  document.title=site.site_name;
  showNotice();
}

async function init() {
  if (state.admin) {
    adminmark.classList.remove('hide');
    logtitle.textContent='Administrator sign in';
    account.value='admin';
    password.value='admin123';
    document.getElementById('showRegister').classList.add('hide');
  }
  loadSite().catch(()=>{});
  if (!state.token) return;
  try {
    const me=await api('/api/me');
    if (me.role !== (state.admin?'ADMIN':'RESIDENT')) throw Error('Use the sign-in page for this account role');
    if (!Array.isArray(me.homes)) throw Error('Restart the server from the current project folder and reload this page.');
    who.textContent=me.display_name;
    state.homes=me.homes;
    state.homeKey='smartHomeActiveHome:'+me.user_id;
    const previous=Number(sessionStorage.getItem(state.homeKey));
    state.homeId=me.homes.find(home=>home.home_id===previous)?.home_id ?? me.homes[0]?.home_id;
    if (!state.admin && me.homes.length) {
      homeSelect.innerHTML=me.homes.map(home=>`<option value="${home.home_id}">${esc(home.home_name)}</option>`).join('');
      homeSelect.value=state.homeId;
      homeSelect.classList.remove('hide');
      homeSelect.addEventListener('change',()=>{
        state.homeId=Number(homeSelect.value);
        state.alertPage=1;
        sessionStorage.setItem(state.homeKey,String(state.homeId));
        go(state.page);
      });
    }
    loginPanel.classList.add('hide');
    main.classList.remove('hide');
    go(state.admin?'adminOverview':'overview');
  } catch(error) {
    state.token='';
    localStorage.removeItem(tokenKey);
    loginerr.textContent=error.message;
  }
}

function go(page) {
  chartObserver?.disconnect();
  state.page=page;
  const view=++state.view;
  renderNav();
  showNotice();
  if (!state.admin && !state.homeId) {
    main.innerHTML='<p class="panel">No homes are assigned to this account.</p>';
    return;
  }
  main.innerHTML='<p class="muted" role="status">Loading…</p>';
  const pages={overview,devices,energy,bills,scenes,alerts,settings,adminOverview,adminUsers,adminDevices,adminScenes,adminConfig,adminBills,adminLogs};
  pages[page]().catch(error=>{
    if (state.view===view) main.innerHTML=`<p class="panel" role="alert">${esc(error.message)}</p>`;
  });
}
async function pageData(url) {
  const view=state.view;
  const data=await api(url);
  return state.view===view ? data : null;
}
async function mutate(url,method,data={},after=()=>go(state.page),onFailure=error=>showNotice(error.message)) {
  const view=state.view;
  try {
    const result=await api(url,{method,body:JSON.stringify(data)});
    if (state.view===view) after(result);
    return result;
  } catch(error) {
    if (state.view===view) onFailure(error);
    return null;
  }
}
function pager(data,handler) {
  if (data.pages<=1) return '';
  return `<div class="pagination"><button class="secondary" onclick="${handler}(${data.page-1})" ${data.page===1?'disabled':''}>Previous</button>
    <span class="muted">Page ${data.page} of ${data.pages} · ${data.total} records</span>
    <button class="secondary" onclick="${handler}(${data.page+1})" ${data.page===data.pages?'disabled':''}>Next</button></div>`;
}
const panel=(title,body)=>`<section class="panel"><h2>${title}</h2>${body}</section>`;
const units={power_w:['Power','W'],temperature_c:['Temperature','°C'],humidity_pct:['Humidity','%'],battery_pct:['Battery','%']};
const number=(value,digits=4)=>new Intl.NumberFormat(undefined,{maximumFractionDigits:digits}).format(value);
const empty=text=>`<p class="muted">${text}</p>`;

function trendMarkup(trend,hourly) {
  const label=bucket=>hourly?bucket.slice(11):bucket.slice(5);
  const ticks=[trend[0],trend[Math.floor(trend.length/2)],trend.at(-1)];
  return `<div class="energy-trend"><div class="chart-frame"><canvas id="energyLine" aria-hidden="true"></canvas></div>
    <div class="chart-labels" aria-hidden="true">${ticks.map(item=>`<span>${esc(label(item.bucket))}</span>`).join('')}</div>
    <details><summary>View trend values</summary><div class="energy-table">
      <table><tr><th>${hourly?'Hour':'Date'}</th><th>Energy (kWh)</th></tr>
      ${trend.map(item=>`<tr><td>${esc(item.bucket)}</td><td>${number(item.kwh)}</td></tr>`).join('')}</table></div></details></div>`;
}
let chartObserver;
function drawTrend(trend) {
  chartObserver?.disconnect();
  const canvas=document.getElementById('energyLine');
  if (!canvas) return;
  function redraw() {
    const {width,height}=canvas.getBoundingClientRect();
    if (!width || !height) return;
    const ratio=devicePixelRatio||1;
    canvas.width=Math.round(width*ratio);
    canvas.height=Math.round(height*ratio);
    const ctx=canvas.getContext('2d');
    ctx.scale(ratio,ratio);
    const left=48, top=15, plotWidth=Math.max(1,width-left-10), plotHeight=height-top-13;
    const max=Math.max(...trend.map(item=>item.kwh),0.01);
    ctx.font='11px Arial';
    ctx.textAlign='right';
    ctx.textBaseline='middle';
    for (let step=0;step<=4;step++) {
      const y=top+plotHeight*(1-step/4);
      ctx.strokeStyle='#dce5f2';
      ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(left+plotWidth,y);ctx.stroke();
      ctx.fillStyle='#52637b';ctx.fillText(number(max*step/4,2),left-6,y);
    }
    ctx.strokeStyle='#246fe0';
    ctx.lineWidth=2;
    ctx.beginPath();
    trend.forEach((item,index)=>{
      const x=left+plotWidth*index/(trend.length-1);
      const y=top+plotHeight*(1-item.kwh/max);
      if (index===0) ctx.moveTo(x,y);
      else ctx.lineTo(x,y);
    });
    ctx.stroke();
  }
  redraw();
  chartObserver=new ResizeObserver(redraw);
  chartObserver.observe(canvas);
}

async function overview() {
  const data=await pageData('/api/dashboard');
  if (!data) return;
  const readings=data.power_sample_at?'Latest sample: '+esc(data.power_sample_at):'No power readings';
  const cards=[
    ['Today energy',number(data.today_kwh)+' kWh','Since midnight'],
    ['Latest sampled power',data.current_power_w===null?'—':number(data.current_power_w,2)+' W',readings],
    ['Online devices',data.online+'/'+data.devices,''],
    ['Estimated monthly bill',data.month_cost==null?'Unavailable':'¥'+number(data.month_cost,2),data.month_cost==null?'Missing tariff for recorded energy':'Month to date'],
  ].map(([label,value,detail])=>`<div class="card"><div class="muted">${label}</div><div class="metric">${value}</div><div class="muted">${detail}</div></div>`).join('');
  const rooms=data.rooms.map(room=>`<div class="row"><span>${esc(room.room_name)}</span><b>${number(room.kwh)} kWh</b></div>`).join('');
  const devices=data.common.map(device=>`<div class="row"><span>${esc(device.device_name)}</span><span title="${esc(device.recorded_at)}">${number(device.power_w,2)} W</span></div>`).join('');
  const alerts=data.todos.map(alert=>`<div class="row"><span><i class="dot ${alert.severity==='HIGH'?'bad':'warn'}"></i>${esc(alert.device_name)}<br>
    <small class="muted">${esc(alert.message)}</small></span><button class="secondary" onclick="resolve(${alert.alert_id})">Handle</button></div>`).join('');
  main.innerHTML=`<div class="pagehead"><h1>Good day, ${esc(who.textContent)}</h1><button class="secondary" onclick="go('energy')">View energy analysis</button></div>
    <div class="grid cards">${cards}</div><div class="grid twocol energy-section">${panel('Today energy trend',trendMarkup(data.trend,true))}
    ${panel('Today energy by room',rooms||empty('No room energy recorded today.'))}</div>
    <div class="grid twocol energy-section">${panel('Highest latest power readings',devices||empty('No power readings yet.'))}${panel('To do',alerts||empty('No open alerts.'))}</div>
    <div class="energy-section">${budgetPanel(data.budget)} <button class="secondary budget-link" onclick="go('bills')">View bills and budget</button></div>`;
  drawTrend(data.trend);
}

async function devices() {
  const data=await pageData('/api/devices');
  if (!data) return;
  main.innerHTML=`<div class="pagehead"><h1>Device management</h1></div><div class="filters">
    <input id="deviceSearch" aria-label="Device name" placeholder="Search device">
    <select id="roomFilter" aria-label="Room"><option value="">All rooms</option>${data.filters.rooms.map(room=>`<option value="${room.room_id}">${esc(room.room_name)}</option>`).join('')}</select>
    <select id="typeFilter" aria-label="Device type"><option value="">All types</option>${data.filters.types.map(type=>`<option value="${type.type_id}">${esc(type.type_name)} · ${number(type.rated_power_w)} W</option>`).join('')}</select>
  </div><div id="deviceList" class="grid threecol"></div>`;
  const view=state.view;
  const list=document.getElementById('deviceList');
  const search=document.getElementById('deviceSearch');
  const room=document.getElementById('roomFilter');
  const type=document.getElementById('typeFilter');
  function draw(items) {
    list.innerHTML=items.map(device=>{
      const readings=device.readings.map(reading=>{
        const [label,unit]=units[reading.metric];
        return `<li><b>${number(reading.metric_value,2)} ${unit}</b> <small class="muted">${label} · ${esc(reading.recorded_at)}</small></li>`;
      }).join('');
      const nextPower=device.power_state==='ON'?'OFF':'ON';
      return `<article class="card device"><span class="tag">${esc(device.room_name)}</span><strong>${esc(device.device_name)}</strong>
        <p class="muted">${esc(device.type_name)} · ${number(device.rated_power_w)} W</p>${readings?`<ul class="device-samples">${readings}</ul>`:empty('No readings yet.')}
        <div class="row"><span><i class="dot ${device.connection_status==='OFFLINE'?'bad':device.power_state==='OFF'?'warn':''}"></i>${device.enabled?device.connection_status+' · '+(device.power_state||'Unknown power'):'Disabled'}</span>
        <button class="secondary" onclick="toggle(${device.device_id},'${nextPower}')" ${device.enabled && device.connection_status==='ONLINE'?'':'disabled'}>Turn ${nextPower.toLowerCase()}</button></div>
        <button class="secondary" data-name="${esc(device.device_name)}" onclick="renameDevice(${device.device_id},this.dataset.name)" ${device.enabled?'':'disabled'}>Rename</button></article>`;
    }).join('')||empty('No matching devices.');
  }
  let latest=0;
  async function filter() {
    const request=++latest;
    const query=new URLSearchParams({search:search.value,room:room.value,type:type.value});
    try {
      const result=await pageData('/api/devices?'+query);
      if (result && request===latest) draw(result.items);
    } catch(error) {
      if (view===state.view && request===latest) showNotice(error.message);
    }
  }
  search.addEventListener('input',filter);
  room.addEventListener('change',filter);
  type.addEventListener('change',filter);
  draw(data.items);
}
function toggle(id,power_state){mutate('/api/device/'+id,'PUT',{power_state});}
function renameDevice(id,name) {
  const value=prompt('New device name',name)?.trim();
  if (value) mutate('/api/device/'+id,'PUT',{device_name:value});
}

async function energy() {
  const period=state.energyPeriod||'day';
  const data=await pageData('/api/energy?period='+period);
  if(!data)return;
  const controls=[['day','Day'],['week','Week'],['month','Month']].map(([key,label])=>
    `<button class="${key===period?'':'secondary'}" aria-pressed="${key===period}" onclick="energyPeriod('${key}')">${label}</button>`).join('');
  const top=data.top.map((device,index)=>`<div class="row"><span>${index+1}. ${esc(device.device_name)}</span><b>${number(device.kwh)} kWh</b></div>`).join('');
  const mix=data.mix.map(type=>{
    const share=data.total?type.kwh/data.total*100:0;
    return `<div class="row"><span>${esc(type.type_name)}</span><b>${number(type.kwh)} kWh · ${number(share,1)}%</b></div>
      <div class="barline" aria-hidden="true"><i style="width:${share}%"></i></div>`;
  }).join('');
  const begin=data.start_at.slice(0,10),last=data.trend.at(-1).bucket.slice(0,10);
  main.innerHTML=`<div class="pagehead"><div><h1>Energy analysis</h1><p class="muted">${esc(begin)}${last===begin?'':' to '+esc(last)} · local time</p></div>
    <div class="energy-controls" aria-label="Energy period">${controls}</div></div>
    <section class="card energy-total"><div class="muted">Total energy</div><div class="metric">${number(data.total)} kWh</div>
    ${data.has_data?'':empty('No energy readings for this period.')}</section>
    <div class="grid twocol energy-section">${panel('Energy trend',trendMarkup(data.trend,period==='day'))}
    ${panel('Top energy devices',top||empty('No device energy recorded.'))}</div>
    <div class="energy-section">${panel('Energy by device type',mix||empty('No device type energy recorded.'))}</div>`;
  drawTrend(data.trend);
}
function energyPeriod(period){state.energyPeriod=period;go('energy');}

const localMonth=()=>new Date().getFullYear()+'-'+String(new Date().getMonth()+1).padStart(2,'0');
const currency=cents=>cents==null?'Unavailable':'¥'+(cents/100).toFixed(2);

async function bills(){return renderBills(false);}
async function adminBills(){return renderBills(true);}
async function renderBills(admin) {
  const month=(admin?state.adminBillMonth:state.billMonth)||localMonth();
  let homes=[],home='';
  if (admin) {
    homes=await pageData('/api/admin/billing-homes');
    if (!homes) return;
    if (!homes.length) {
      main.innerHTML='<div class="pagehead"><h1>Monthly bills</h1></div>'+panel('Billing',empty('No homes are registered.'));
      return;
    }
    home=homes.some(entry=>entry.home_id===state.billHome)?state.billHome:homes[0].home_id;
  }
  const query=new URLSearchParams(admin?{month,home}:{month});
  const data=await pageData((admin?'/api/admin/bills?':'/api/bills?')+query);
  if (!data) return;
  const labels={ISSUED:'Issued',PREVIEW:'Preview'};
  const homeChoices=homes.map(entry=>`<option value="${entry.home_id}" ${entry.home_id===home?'selected':''}>${esc(entry.home_name)}</option>`).join('');
  const filters=`<div class="filters">${admin?`<label>Home <select id="billHome">${homeChoices}</select></label>`:''}
    <label>Month <input id="billMonth" type="month" value="${esc(month)}" max="${localMonth()}" required></label>
    <button class="secondary" onclick="changeBill()">View month</button></div>`;
  const stats=`<div class="grid threecol">
    <div class="card"><div class="muted">Status</div><div class="metric">${labels[data.status]}</div>
      <div class="muted">${data.issued_at?'Issued '+esc(data.issued_at):'Calculated from hourly energy records'}</div></div>
    <div class="card"><div class="muted">Energy</div><div class="metric">${number(data.total_kwh)} kWh</div></div>
    <div class="card"><div class="muted">Amount</div><div class="metric">${currency(data.total_amount)}</div></div></div>`;
  const details=data.lines.map(line=>`<tr><td>${esc(line.period_name)}</td><td>${esc(line.plan_name)}<br>
    <small class="muted">From ${esc(line.effective_from)}</small></td><td>${number(line.kwh)}</td>
    <td>${number(line.price_per_kwh,6)}</td><td>${currency(line.amount)}</td></tr>`).join('');
  const byPeriod=new Map();
  for (const line of data.lines) byPeriod.set(line.period_name,(byPeriod.get(line.period_name)||0)+line.kwh);
  const shares=[...byPeriod].map(([name,kwh])=>{
    const share=data.total_kwh?kwh/data.total_kwh*100:0;
    return `<div class="row"><span>${esc(name)}</span><b>${number(kwh)} kWh · ${number(share,1)}%</b></div>
      <div class="barline"><i style="width:${Math.min(100,share)}%"></i></div>`;
  }).join('');
  const missing=data.missing_dates?.length>0;
  const previous=missing?empty('Amount comparison requires complete tariff coverage.'):data.previous?`<div class="row"><span>${esc(data.previous.bill_month)}</span>
    <b>${number(data.previous.total_kwh)} kWh · ${currency(data.previous.total_amount)}</b></div>
    <div class="row"><span>${esc(month)}</span><b>${number(data.total_kwh)} kWh · ${currency(data.total_amount)}</b></div>
    <p class="muted">Amount change ${data.total_amount>=data.previous.total_amount?'+':'−'}${currency(Math.abs(data.total_amount-data.previous.total_amount))}</p>`:
    empty('The previous month has no issued bill.');
  main.innerHTML=`<div class="pagehead"><h1>Monthly bills</h1></div>${filters}${stats}
    ${missing?panel('Missing tariff',esc(data.missing_dates.join(', '))+' · The total amount is unavailable until every reading has a rate.'):''}
    ${admin&&data.status==='PREVIEW'?`<div class="energy-section inline-actions"><button onclick="issueSelectedBill(${home},'${esc(month)}')" ${data.can_issue?'':'disabled'}>Issue bill</button>
      ${month===localMonth()?'<span class="muted">The current month can be previewed until it closes.</span>':''}</div>`:''}
    <div class="energy-section">${panel('Bill lines',details?`<div class="table-scroll"><table><tr><th>Period</th><th>Tariff</th><th>Energy (kWh)</th>
      <th>Rate (¥/kWh)</th><th>Amount</th></tr>${details}</table></div>`:empty(missing?'No priced lines for this month.':'No energy was recorded in this month.'))}</div>
    <div class="grid twocol energy-section">${panel('Usage by period',shares||empty('No usage to compare.'))}${panel('Previous issued month',previous)}</div>
    ${admin?'':`<div class="energy-section">${budgetPanel(data.budget,data.can_set_budget)}</div>`}`;
  state.activeBudget=data.budget;
}
function budgetPanel(data,canEdit=false) {
  const budget=data.budget;
  const used=number(data.used_kwh);
  const summary=budget?`<div class="row"><span>Used ${used} kWh of ${number(budget.limit_kwh)} kWh</span>
    <b>${number(data.used_kwh/budget.limit_kwh*100,1)}%</b></div>
    <div class="barline" aria-hidden="true"><i style="width:${Math.min(100,data.used_kwh/budget.limit_kwh*100)}%"></i></div>
    <p class="muted">Warning at ${number(budget.warn_ratio*100,2)}% · ${number(budget.limit_kwh*budget.warn_ratio)} kWh</p>`:
    empty('Used '+used+' kWh this month. No budget has been set.');
  const alert=data.alert?`<p>Budget alert · ${data.alert.status==='OPEN'?'Open':'Resolved'}</p>`:'';
  return panel('Monthly budget · '+esc(data.month),summary+alert+
    (canEdit?'<button onclick="editBudget()">Set budget</button>':''));
}
function editBudget() {
  const previous=state.activeBudget?.budget;
  const fields=`<label>Monthly limit (kWh) <input name="limit_kwh" type="number" min="0.000001" step="any" required value="${previous?.limit_kwh??''}"></label>
    <label>Warn at (%) <input name="warning_percent" type="number" min="0.0001" max="100" step="any" required value="${previous?+(previous.warn_ratio*100).toFixed(6):80}"></label>`;
  openEditor('Set monthly budget',fields,(form,done,fail)=>mutate('/api/budget','PUT',{
    limit_kwh:form.elements.limit_kwh.value,warn_ratio:Number(form.elements.warning_percent.value)/100,
  },result=>{done(result);go('bills');},fail));
}
function changeBill() {
  const field=document.getElementById('billMonth');
  if (!field.reportValidity()) return;
  if (state.admin) {
    state.adminBillMonth=field.value;
    state.billHome=Number(document.getElementById('billHome').value);
  } else state.billMonth=field.value;
  go(state.page);
}
function issueSelectedBill(home,month) {
  if (!confirm('Issue the bill for '+month+'? The totals and lines will be frozen.')) return;
  mutate('/api/admin/bills','POST',{home_id:home,bill_month:month});
}
function openEditor(title, fields, onSubmit) {
  const dialog=document.createElement('dialog');
  dialog.className='editor';
  dialog.innerHTML=`<h2>${title}</h2><form>
    <div class="editor-fields">${fields}</div><p class="editor-error" role="alert"></p>
    <div class="edit-footer"><button type="button" class="secondary" data-cancel>Cancel</button><button>Save</button></div></form>`;
  const form=dialog.querySelector('form');
  const error=dialog.querySelector('.editor-error');
  const save=form.querySelector('.edit-footer button:last-child');
  dialog.querySelector('[data-cancel]').onclick=()=>dialog.close();
  dialog.addEventListener('close',()=>dialog.remove(),{once:true});
  form.addEventListener('submit',async event=>{
    event.preventDefault();
    error.textContent='';
    save.disabled=true;
    try {
      await onSubmit(form,result=>{
        if (result) dialog.close();
      },failure=>{error.textContent=failure.message;});
    } finally { save.disabled=false; }
  });
  main.append(dialog);
  dialog.showModal();
  return form;
}

async function scenes() {
  const data=await pageData('/api/scenes');
  if(!data)return;
  state.automation=data;
  const available=data.devices.some(device=>device.enabled);
  const cards=data.scenes.map(scene=>`<article class="card scene-card"><h2>${esc(scene.scene_name)}</h2>
    <p class="muted">${scene.actions.length} device actions</p>
    <div class="inline-actions"><button onclick="runScene(${scene.scene_id})">Run now</button>
      <button class="secondary" onclick="editAutomation('scene',${scene.scene_id})">Edit</button>
      <button class="danger" onclick="removeAutomation('scene',${scene.scene_id})">Remove</button></div></article>`).join('');
  const rules=data.rules.map(rule=>`<div class="row"><span><b>${esc(rule.rule_name)}</b><br>
    <small class="muted">${esc(rule.condition_description)}</small>
    ${rule.last_run_at?`<br><small class="muted">${rule.last_source==='MANUAL'?'Manual':'Demo'} run · ${esc(rule.last_result)} · ${esc(rule.last_run_at)}</small>`:''}</span>
    <div class="inline-actions"><button onclick="runManualRule(${rule.rule_id})" ${rule.enabled?'':'disabled'}>Run rule</button>
    <label><input type="checkbox" ${rule.enabled?'checked':''}
      onchange="setRule(${rule.rule_id},this)"> Enabled</label>
      <button class="secondary" onclick="editAutomation('rule',${rule.rule_id})">Edit</button>
      <button class="danger" onclick="removeAutomation('rule',${rule.rule_id})">Remove</button></div></div>`).join('');
  main.innerHTML=`<div class="pagehead"><h1>Scenes and automation</h1><button onclick="editAutomation('scene')" ${available?'':'disabled'}>New scene</button></div>
    <div class="grid threecol">${cards||empty('No published scenes.')}</div>
    <div class="energy-section">${panel('Automation rules',rules+`<div class="energy-section"><button onclick="editAutomation('rule')" ${available?'':'disabled'}>New rule</button></div>`)}</div>`;
}
function editAutomation(kind,id) {
  const isScene=kind==='scene';
  const collection=isScene?state.automation.scenes:state.automation.rules;
  const item=collection.find(entry=>entry[kind+'_id']===id);
  const actionField=isScene?'target_status':'action_name';
  const parentOptions=state.automation.rules.filter(rule=>rule.rule_id!==id).map(rule=>
    `<option value="${rule.rule_id}" ${item?.parent_rule_id===rule.rule_id?'selected':''}>${esc(rule.rule_name)}</option>`).join('');
  const fields=`<label>${isScene?'Scene':'Rule'} name <input name="name" required maxlength="120" value="${esc(item?.[kind+'_name'])}"></label>
    ${isScene?'':`<label>Condition <textarea name="condition" required maxlength="500">${esc(item?.condition_description)}</textarea></label>
      <label>Parent rule <select name="parent"><option value="">None</option>${parentOptions}</select></label>`}
    <div><b>Device actions</b><div data-actions></div><button type="button" class="secondary" data-add-action>Add action</button></div>`;
  const form=openEditor((id?'Edit ':'New ')+kind,fields,async (form,done,fail)=>{
    const fields=new FormData(form);
    const actions=[...form.querySelectorAll('.editor-action')].map(row=>({
      device_id:row.querySelector('[data-device]').value,
      [actionField]:row.querySelector('[data-action]').value,
    }));
    const payload={[kind+'_name']:fields.get('name'),actions};
    if (!isScene) {
      payload.condition_description=fields.get('condition');
      payload.parent_rule_id=fields.get('parent')||null;
    }
    const endpoint=id?'/api/'+kind+'/'+id:(isScene?'/api/scenes':'/api/rules');
    await mutate(endpoint,id?'PUT':'POST',payload,result=>{done(result);go('scenes');},fail);
  });
  function addAction(item={}) {
    const row=document.createElement('div');
    row.className='editor-action';
    const devices=state.automation.devices.filter(device=>device.enabled || device.device_id===item.device_id);
    const values=isScene?['ON','OFF']:['TURN_ON','TURN_OFF','NOTIFY'];
    row.innerHTML=`<select data-device aria-label="Action device" required>
      ${devices.map(device=>`<option value="${device.device_id}" ${item.device_id===device.device_id?'selected':''}>
      ${esc(device.device_name)}${device.enabled?'':' (disabled)'}</option>`).join('')}</select>
      <select data-action aria-label="Device action">${values.map(value=>
        `<option ${item[actionField]===value?'selected':''}>${value}</option>`).join('')}</select>
      <button class="danger" type="button">Remove action</button>`;
    row.querySelector('button').onclick=()=>row.remove();
    form.querySelector('[data-actions]').append(row);
  }
  (item?.actions.length?item.actions:[{}]).forEach(addAction);
  form.querySelector('[data-add-action]').onclick=()=>addAction();
}
function removeAutomation(kind,id) {
  if (!confirm('Remove this '+kind+'? Execution history is retained.')) return;
  mutate('/api/'+kind+'/'+id,'DELETE',{},result=>{
    go('scenes');
    if (result.archived) showNotice('Archived to retain execution history.');
  });
}
function runScene(id) {
  mutate('/api/scene/'+id+'/run','POST',{},data=>showNotice('Scene executed. '+data.actions+' actions applied.'));
}
function runManualRule(id) {
  mutate('/api/rule/'+id+'/run','POST',{},data=>{
    go('scenes');
    showNotice(data.result==='SUCCESS'?'Rule executed. '+data.actions+' actions applied.':'Rule failed. Actions rolled back. '+data.error);
  });
}
async function setRule(id,input) {
  const enabled=input.checked;
  input.disabled=true;
  if (!await mutate('/api/rule/'+id,'PUT',{enabled},()=>{})) input.checked=!enabled;
  input.disabled=false;
}

async function alerts() {
  const selected=state.alertStatus||'ALL';
  const data=await pageData('/api/alerts?status='+selected+'&page='+(state.alertPage||1));
  if (!data) return;
  const cards=[['Open',data.counts.find(item=>item.status==='OPEN')?.count||0],
    ['Resolved',data.counts.find(item=>item.status==='RESOLVED')?.count||0],['High severity',data.high]];
  const list=data.items.map(item=>`<tr><td><span class="tag ${item.severity}">${item.severity}</span></td>
    <td><b>${esc(item.device_name)}</b><br><small class="muted">${esc(item.message)}</small></td>
    <td>${esc(item.created_at)}</td><td>${item.status==='OPEN'?
      `<button class="secondary" onclick="resolve(${item.alert_id})">Resolve</button>`:'Resolved'}</td></tr>`).join('');
  main.innerHTML=`<div class="pagehead"><h1>Alert centre</h1><select aria-label="Alert status" onchange="alertFilter(this.value)">
    ${[['ALL','All status'],['OPEN','Open'],['RESOLVED','Resolved']].map(([value,label])=>
      `<option value="${value}" ${selected===value?'selected':''}>${label}</option>`).join('')}</select></div>
    <div class="grid threecol">${cards.map(([label,count])=>`<div class="card"><div class="muted">${label}</div><div class="metric">${count}</div></div>`).join('')}</div>
    <div style="margin-top:20px">${panel('Alert list',list?
      `<table><tr><th>Severity</th><th>Source and message</th><th>Time</th><th>Status</th></tr>${list}</table>${pager(data,'alertPage')}`:
      '<p class="muted">No alerts match this filter.</p>')}</div>`;
}
function alertFilter(value){state.alertStatus=value;alertPage(1);}
function alertPage(page){state.alertPage=page;go('alerts');}
function resolve(id){mutate('/api/alert/'+id,'PUT');}

async function settings() {
  const data=await pageData('/api/settings');
  if (!data) return;
  const owner=data.home.member_role==='OWNER';
  const memberButtons=owner?'<div class="energy-section"><button onclick="addMember()">Add member</button></div>':'';
  const roomButtons=owner?'<div class="energy-section"><button onclick="addRoom()">Add room</button></div>':'';
  const members=data.members.map(member=>`<div class="row"><span>${esc(member.display_name)} · ${esc(member.phone)}</span>
    <span class="row-actions"><span class="tag">${member.member_role}</span>
      ${owner && member.member_role==='MEMBER'?`<button class="danger" onclick="removeMember(${member.user_id})">Remove</button>`:''}</span></div>`).join('');
  const rooms=data.rooms.map(room=>`<div class="row"><span>Floor ${room.floor_no} · ${esc(room.room_name)}</span>
    ${owner?`<span class="row-actions"><button class="secondary" data-name="${esc(room.room_name)}"
      onclick="editRoom(${room.room_id}, this.dataset.name, ${room.floor_no})">Edit</button>
      <button class="danger" onclick="removeRoom(${room.room_id})">Remove</button></span>`:''}</div>`).join('');
  const profile=`<label>Display name <input id="dn" value="${esc(data.profile.display_name)}"></label>
    <label>Email <input type="email" id="em" value="${esc(data.profile.email)}"></label> <button onclick="saveProfile()">Save profile</button>`;
  const preference=`<label><input id="ea" type="checkbox" ${data.preference.energy_alert?'checked':''}> Energy anomaly</label><br>
    <label><input id="da" type="checkbox" ${data.preference.device_off_alert?'checked':''}> Device off alert</label><br>
    <label><input id="wr" type="checkbox" ${data.preference.weekly_report?'checked':''}> Weekly report</label><br>
    <label>Comfort temperature (°C) <input id="ct" type="number" min="5" max="40" value="${data.preference.comfort_temperature??28}"></label>
    <button onclick="savePref()">Save preference</button>`;
  const homeInfo=`<div class="row members-home"><span><strong>${esc(data.home.home_name)}</strong><small class="muted">${esc(data.home.address)}</small></span>
    <span class="tag">${data.home.member_role}</span></div><h3>Members</h3>${members}${memberButtons}`;
  const price=data.price?`${esc(data.price.plan_name)} · ${data.price.periods.length===1?
    '¥'+number(data.price.periods[0].price_per_kwh,6)+'/kWh':'Time-of-use rates'}`:'No active tariff';
  main.innerHTML=`<div class="pagehead"><h1>Settings</h1></div>
    <div class="grid twocol">${panel('Personal profile',profile)}${panel('Notification preferences',preference)}</div>
    <div class="grid twocol" style="margin-top:20px">${panel('Homes and members',homeInfo)}
    ${panel('Rooms and tariff',rooms+roomButtons+'<p class="muted">'+price+'</p>')}</div>`;
}
function saveProfile(){mutate('/api/settings','PUT',{profile:{display_name:dn.value,email:em.value}},()=>{
  who.textContent=dn.value.trim();
  go('settings');
});}
function savePref(){mutate('/api/settings','PUT',{preference:{energy_alert:ea.checked,device_off_alert:da.checked,weekly_report:wr.checked,comfort_temperature:ct.value}});}
function addRoom(){
  openEditor('Add room',`<label>Room name <input name="room_name" required maxlength="120"></label>
    <label>Floor <input name="floor_no" type="number" step="1" required placeholder="e.g. 2 or -1"></label>`,
    (form,done,fail)=>mutate('/api/settings','POST',{room:Object.fromEntries(new FormData(form))},
      result=>{done(result);go('settings');},fail));
}
function editRoom(id,currentName,currentFloor){
  const name=prompt('Room name',currentName);
  if (name===null) return;
  const floor=prompt('Floor',currentFloor);
  if (floor!==null) mutate('/api/settings','PUT',{room:{room_id:id,room_name:name,floor_no:floor}});
}
function removeRoom(id){if(confirm('Remove this room?')) mutate('/api/settings','DELETE',{remove_room:id});}
function addMember() {
  let pendingPhone=null;
  const form=openEditor('Add member',`<label>Resident phone <input name="phone" type="tel" required maxlength="120"></label>
    <div data-member-result aria-live="polite"></div>`,async (form,done,fail)=>{
      const phone=form.elements.phone.value.trim();
      if (pendingPhone===phone) {
        await mutate('/api/settings','POST',{add_member:phone},result=>{done(result);go('settings');},fail);
        return;
      }
      try {
        const result=await api('/api/settings/member-lookup?'+new URLSearchParams({phone}));
        if (phone!==form.elements.phone.value.trim()) return;
        const messages={not_found:'No resident account was found.',disabled:'This resident account is disabled.',member:'This resident already belongs to this home.'};
        const preview=form.querySelector('[data-member-result]');
        if (result.status==='available') {
          preview.innerHTML=`<div class="row"><b>${esc(result.member.display_name)}</b><span>${esc(result.member.phone)}</span></div>`;
          pendingPhone=phone;
          submit.textContent='Add member';
        } else {
          preview.textContent=messages[result.status];
        }
      } catch(error) { fail(error); }
    });
  const submit=form.querySelector('.edit-footer button:last-child');
  submit.textContent='Search';
  form.elements.phone.addEventListener('input',()=>{
    pendingPhone=null;
    form.querySelector('[data-member-result]').textContent='';
    submit.textContent='Search';
  });
}
function removeMember(id){if(confirm('Remove this member?')) mutate('/api/settings','DELETE',{remove_member:id});}

async function adminOverview(){let d=await pageData('/api/admin/dashboard');if(!d)return;main.innerHTML=`<div class="pagehead"><div><h1>Platform overview</h1><p class="muted">Administration metrics and audit activity.</p></div></div><div class="grid cards">${[['Homes',d.homes],['Residents',d.users],['Devices',d.devices],['Open alerts',d.open_alerts]].map(x=>`<div class="card"><div class="muted">${x[0]}</div><div class="metric">${x[1]}</div></div>`).join('')}</div><div style="margin-top:20px">${panel('Recent operation log',`<table><tr><th>Time</th><th>Administrator</th><th>Action</th><th>Details</th></tr>${d.logs.map(x=>`<tr><td>${x.created_at}</td><td>${esc(x.display_name)}</td><td>${esc(x.action_type)}</td><td>${esc(x.details)}</td></tr>`).join('')||'<tr><td colspan="4">No administrator operations yet.</td></tr>'}</table>`)}</div>`}
async function adminUsers() {
  const data=await pageData('/api/admin/users');
  if(!data)return;
  state.adminHomes=data.homes;
  state.adminUserRows=data.users;
  const filter=state.adminUserFilter||{name:'',phone:'',status:'',role:''};
  const homeFilter=state.adminHomeFilter||{name:'',address:''};
  const controls=`<div class="filters"><input id="userNameFilter" aria-label="Search by user name" placeholder="User name">
    <input id="userPhoneFilter" aria-label="Search by phone" placeholder="Phone number">
    <select id="userStatusFilter" aria-label="User status"><option value="">All statuses</option><option value="ACTIVE">Active</option><option value="DISABLED">Disabled</option></select>
    <select id="userRoleFilter" aria-label="User role"><option value="">All roles</option><option value="RESIDENT">Resident</option><option value="ADMIN">Administrator</option></select>
    <button id="searchUserFilters" type="button">Search</button>
    <button class="secondary" id="clearUserFilters" type="button">Clear</button></div><div id="userRows"></div>`;
  const homeControls=`<div class="filters"><input id="homeNameFilter" aria-label="Search by home name" placeholder="Home">
    <input id="homeAddressFilter" aria-label="Search by address" placeholder="Address">
    <button id="searchHomeFilters" type="button">Search</button>
    <button class="secondary" id="clearHomeFilters" type="button">Clear</button></div><div id="homeRows"></div>`;
  main.innerHTML=`<div class="pagehead"><h1>Users and homes</h1></div>
    ${panel('User administration',controls)}
    <div class="energy-section">${panel('Home records',homeControls)}</div>`;
  const name=document.getElementById('userNameFilter');
  const phone=document.getElementById('userPhoneFilter');
  const status=document.getElementById('userStatusFilter');
  const role=document.getElementById('userRoleFilter');
  name.value=filter.name;
  phone.value=filter.phone;
  status.value=filter.status;
  role.value=filter.role;
  function apply() {
    const current={name:name.value,phone:phone.value,status:status.value,role:role.value};
    state.adminUserFilter=current;
    const nameQuery=current.name.trim().toLowerCase();
    const phoneQuery=current.phone.trim().toLowerCase();
    const matched=state.adminUserRows.filter(item=>
      (!nameQuery || item.display_name.toLowerCase().includes(nameQuery)) &&
      (!phoneQuery || String(item.phone).toLowerCase().includes(phoneQuery)) &&
      (!current.status || item.status===current.status) &&
      (!current.role || item.role===current.role));
    const rows=matched.map(item=>`<tr><td>${esc(item.display_name)}</td><td>${esc(item.phone)}</td>
      <td>${esc(item.role)}</td><td>${esc(item.status)}</td><td>${item.role==='RESIDENT'?
        `<button class="secondary" onclick="userStatus(${item.user_id},'${item.status==='ACTIVE'?'DISABLED':'ACTIVE'}')">
        ${item.status==='ACTIVE'?'Disable':'Enable'}</button>`:''}</td></tr>`).join('');
    document.getElementById('userRows').innerHTML=`<div class="table-scroll"><table><tr><th>User</th><th>Phone</th><th>Role</th><th>Status</th><th></th></tr>${rows||
      '<tr><td colspan="5" class="muted">No users match these filters.</td></tr>'}</table></div>
      <p class="muted">${matched.length} of ${state.adminUserRows.length} users</p>`;
  }
  document.getElementById('searchUserFilters').onclick=apply;
  document.getElementById('clearUserFilters').onclick=()=>{name.value=phone.value=status.value=role.value='';apply();};
  const homeName=document.getElementById('homeNameFilter');
  const homeAddress=document.getElementById('homeAddressFilter');
  homeName.value=homeFilter.name;
  homeAddress.value=homeFilter.address;
  function applyHomes() {
    const current={name:homeName.value,address:homeAddress.value};
    state.adminHomeFilter=current;
    const nameQuery=current.name.trim().toLowerCase();
    const addressQuery=current.address.trim().toLowerCase();
    const matched=state.adminHomes.filter(home=>
      (!nameQuery || home.home_name.toLowerCase().includes(nameQuery)) &&
      (!addressQuery || home.address.toLowerCase().includes(addressQuery)));
    const rows=matched.map(home=>`<tr><td>${esc(home.home_name)}</td><td>${esc(home.address)}</td>
      <td><button class="danger" onclick="deleteHome(${home.home_id})">Delete empty home</button></td></tr>`).join('');
    document.getElementById('homeRows').innerHTML=`<div class="table-scroll"><table><tr><th>Home</th><th>Address</th><th></th></tr>${rows||
      '<tr><td colspan="3" class="muted">No homes match these filters.</td></tr>'}</table></div>
      <p class="muted">${matched.length} of ${state.adminHomes.length} homes</p>`;
  }
  document.getElementById('searchHomeFilters').onclick=applyHomes;
  document.getElementById('clearHomeFilters').onclick=()=>{homeName.value=homeAddress.value='';applyHomes();};
  apply();
  applyHomes();
}
function userStatus(id,status){mutate('/api/admin/user/'+id,'PUT',{status});}
function deleteHome(id){if(confirm('Delete this empty home?'))mutate('/api/admin/home/'+id,'DELETE');}
function homesFromRooms(rooms) {
  const homes=[];
  const seen=new Set();
  for (const room of rooms) {
    if (seen.has(room.home_id)) continue;
    seen.add(room.home_id);
    homes.push({home_id:room.home_id,home_name:room.home_name});
  }
  return homes;
}
function typeNamesFrom(types) {
  return [...new Set(types.map(type=>type.type_name))].sort((a,b)=>a.localeCompare(b));
}
function roomChoices(rooms, homeId, selectedId, withHome) {
  return rooms.filter(room=>!homeId || String(room.home_id)===String(homeId)).map(room=>
    `<option value="${room.room_id}" ${String(room.room_id)===String(selectedId)?'selected':''}>${withHome?esc(room.home_name)+' / ':''}${esc(room.room_name)}</option>`).join('');
}
function wattChoices(types, typeName, selectedId) {
  return types.filter(type=>type.type_name===typeName)
    .sort((a,b)=>a.rated_power_w-b.rated_power_w || a.type_id-b.type_id)
    .map(type=>`<option value="${type.type_id}" ${String(type.type_id)===String(selectedId)?'selected':''}>${number(type.rated_power_w,2)} W</option>`).join('');
}
function powerQuery(value) {
  return value.trim().toLowerCase().replace(/,/g,'').replace(/\s*w$/,'').trim();
}
async function adminDevices() {
  const data=await pageData('/api/admin/devices');
  if (!data) return;
  state.adminDeviceCatalog=data;
  const homes=homesFromRooms(data.rooms);
  const typeNames=typeNamesFrom(data.types);
  const homeOptions=homes.map(home=>`<option value="${home.home_id}">${esc(home.home_name)}</option>`).join('');
  const typeOptions=typeNames.map(name=>`<option>${esc(name)}</option>`).join('');
  const filters=`<div class="filters"><select id="adminHomeFilter" aria-label="Filter by home"><option value="">All homes</option>${homeOptions}</select>
    <select id="adminRoomFilter" aria-label="Filter by room"><option value="">All rooms</option></select>
    <select id="adminTypeFilter" aria-label="Filter by type"><option value="">All types</option>${typeOptions}</select>
    <button id="searchAdminDevices" type="button">Search</button>
    <button class="secondary" id="clearAdminDevices" type="button">Clear</button></div><div id="adminDeviceList"></div>`;
  const create=`<div class="filters"><input id="newdev" aria-label="Device name" placeholder="Device name" maxlength="120">
    <select id="newhome" aria-label="Home">${homeOptions}</select>
    <select id="newroom" aria-label="Room"></select>
    <select id="newtypeName" aria-label="Device type">${typeOptions}</select>
    <select id="newtypePower" aria-label="Rated power (W)"></select>
    <button type="button" onclick="createDevice()">Add device</button></div>`;
  const typeFilters=`<div class="filters"><input id="typeNameFilter" aria-label="Type name" placeholder="Type name">
    <input id="typePowerFilter" aria-label="Rated power (W)" placeholder="Rated power (W)">
    <button id="searchDeviceTypes" type="button">Search</button>
    <button class="secondary" id="clearDeviceTypes" type="button">Clear</button></div>
    <div id="deviceTypeGroups"></div><div class="energy-section"><button type="button" onclick="editDeviceType()">Add type</button></div>`;
  main.innerHTML=`<div class="pagehead"><h1>Device maintenance</h1></div>
    ${panel('Registered devices',filters)}
    <div class="energy-section">${panel('Add device',create)}</div>
    <div class="energy-section">${panel('Device types',typeFilters)}</div>`;
  const home=document.getElementById('adminHomeFilter');
  const room=document.getElementById('adminRoomFilter');
  const type=document.getElementById('adminTypeFilter');
  const saved=state.deviceQuery||{home:'',room:'',type:''};
  home.value=saved.home;
  type.value=saved.type;
  function fillFilterRooms(selected=room.value) {
    room.innerHTML=`<option value="">All rooms</option>${roomChoices(data.rooms,home.value,selected,!home.value)}`;
    if (![...room.options].some(option=>option.value===String(selected))) room.value='';
  }
  fillFilterRooms(saved.room);
  function renderRegistered() {
    const current=state.deviceQuery||{home:'',room:'',type:''};
    const matched=data.items.filter(device=>
      (!current.home || String(device.home_id)===String(current.home)) &&
      (!current.room || String(device.room_id)===String(current.room)) &&
      (!current.type || device.type_name===current.type));
    document.getElementById('adminDeviceList').innerHTML=groupedDevices(data,matched,!!(current.home||current.room||current.type))+
      `<p class="muted">${matched.length} of ${data.items.length} devices</p>`;
  }
  function applyDevices() {
    state.deviceQuery={home:home.value,room:room.value,type:type.value};
    renderRegistered();
  }
  home.onchange=()=>fillFilterRooms('');
  document.getElementById('searchAdminDevices').onclick=applyDevices;
  document.getElementById('clearAdminDevices').onclick=()=>{home.value=type.value='';room.value='';fillFilterRooms();applyDevices();};
  applyDevices();
  const newHome=document.getElementById('newhome');
  const newRoom=document.getElementById('newroom');
  const newType=document.getElementById('newtypeName');
  const newPower=document.getElementById('newtypePower');
  const fillNewRooms=()=>{newRoom.innerHTML=roomChoices(data.rooms,newHome.value,newRoom.value,false);};
  const fillNewPowers=()=>{newPower.innerHTML=wattChoices(data.types,newType.value,newPower.value);};
  newHome.onchange=fillNewRooms;
  newType.onchange=()=>{newPower.innerHTML=wattChoices(data.types,newType.value,'');};
  fillNewRooms();
  fillNewPowers();
  const typeName=document.getElementById('typeNameFilter');
  const typePower=document.getElementById('typePowerFilter');
  const typeSaved=state.deviceTypeQuery||{name:'',power:''};
  typeName.value=typeSaved.name;
  typePower.value=typeSaved.power;
  function applyTypes() {
    state.deviceTypeQuery={name:typeName.value,power:typePower.value};
    const nameQuery=typeName.value.trim().toLowerCase();
    const ratedQuery=powerQuery(typePower.value);
    const matched=data.types.filter(item=>{
      const raw=String(item.rated_power_w).toLowerCase();
      const formatted=number(item.rated_power_w,2).toLowerCase().replace(/,/g,'');
      return (!nameQuery || item.type_name.toLowerCase().includes(nameQuery)) &&
        (!ratedQuery || raw.includes(ratedQuery) || formatted.includes(ratedQuery));
    });
    const names=typeNamesFrom(matched);
    const searching=!!(nameQuery||ratedQuery);
    const groups=names.map(name=>{
      const rows=matched.filter(item=>item.type_name===name)
        .sort((a,b)=>a.rated_power_w-b.rated_power_w || a.type_id-b.type_id);
      const body=rows.map(item=>{
        const count=data.items.filter(device=>device.type_id===item.type_id).length;
        return `<div class="row"><span>${number(item.rated_power_w,2)} W <span class="muted">${count} devices</span></span>
          <div class="inline-actions"><button class="secondary" onclick="editDeviceType(${item.type_id})">Edit</button>
          <button class="danger" onclick="deleteDeviceType(${item.type_id})">Delete</button></div></div>`;
      }).join('');
      return `<details class="device-group" ${searching?'open':''}><summary><b>${esc(name)}</b>
        <span class="muted">${rows.length} rated power${rows.length===1?'':'s'}</span></summary>${body}</details>`;
    }).join('')||empty('No device types match these filters.');
    document.getElementById('deviceTypeGroups').innerHTML=groups+
      `<p class="muted">${matched.length} of ${data.types.length} device types</p>`;
  }
  document.getElementById('searchDeviceTypes').onclick=applyTypes;
  document.getElementById('clearDeviceTypes').onclick=()=>{typeName.value=typePower.value='';applyTypes();};
  applyTypes();
}
function groupedDevices(data, items, openGroups) {
  if (!items.length) return empty('No devices match these filters.');
  const ownersByHome=new Map();
  for (const owner of data.owners) {
    if (!ownersByHome.has(owner.home_id)) ownersByHome.set(owner.home_id,[]);
    ownersByHome.get(owner.home_id).push(owner);
  }
  const groups=new Map();
  for (const device of items) {
    const owners=ownersByHome.get(device.home_id)||[];
    const lead=owners[0];
    const ownerId=lead?.user_id??0;
    if (!groups.has(ownerId)) groups.set(ownerId,{label:lead?.display_name||'Unassigned owner',homes:new Map()});
    const group=groups.get(ownerId);
    if (!group.homes.has(device.home_id)) group.homes.set(device.home_id,{name:device.home_name,owners,devices:[]});
    group.homes.get(device.home_id).devices.push(device);
  }
  return [...groups.values()].sort((a,b)=>a.label.localeCompare(b.label)).map(group=>{
    const homes=[...group.homes.values()].map(home=>{
      const devices=home.devices.map(device=>`<tr><td>${esc(device.device_name)}</td><td>${esc(device.room_name)}</td>
        <td>${esc(device.type_name)}</td><td>${device.enabled?device.connection_status+' · '+(device.power_state||'Unknown power'):'Disabled'}</td>
        <td><div class="inline-actions"><button class="secondary" onclick="editAdminDevice(${device.device_id})">Edit</button>
        <button class="secondary" onclick="deviceEnabled(${device.device_id},${!device.enabled})">${device.enabled?'Disable':'Enable'}</button></div></td></tr>`).join('');
      const owners=home.owners.length>1?` <span class="muted">· Owners ${home.owners.map(owner=>esc(owner.display_name)).join(', ')}</span>`:'';
      return `<h3>${esc(home.name)}${owners}</h3><div class="table-scroll">
        <table><tr><th>Device</th><th>Room</th><th>Type</th><th>Status</th><th></th></tr>${devices}</table></div>`;
    }).join('');
    const count=[...group.homes.values()].reduce((sum,home)=>sum+home.devices.length,0);
    return `<details class="device-group" ${openGroups||groups.size===1?'open':''}>
      <summary><b>${esc(group.label)}</b> <span class="muted">${count} devices</span></summary>${homes}</details>`;
  }).join('');
}
function createDevice(){
  const name=document.getElementById('newdev').value.trim();
  const home=document.getElementById('newhome').value;
  const room=document.getElementById('newroom').value;
  const type=document.getElementById('newtypePower').value;
  if (!name || name.length>120) { showNotice('Device name must contain 1 to 120 characters'); return; }
  if (!home || !room) { showNotice('Select a home and a room'); return; }
  if (!type) { showNotice('Select a device type and rated power'); return; }
  mutate('/api/admin/devices','POST',{device_name:name,room_id:room,type_id:type});
}
function deviceEnabled(id,enabled){mutate('/api/admin/device/'+id,'PUT',{enabled});}
function editAdminDevice(id) {
  const catalog=state.adminDeviceCatalog;
  const device=catalog.items.find(item=>item.device_id===id);
  const rooms=catalog.rooms.filter(room=>room.home_id===device.home_id).map(room=>
    `<option value="${room.room_id}" ${room.room_id===device.room_id?'selected':''}>${esc(room.room_name)}</option>`).join('');
  const current=catalog.types.find(type=>type.type_id===device.type_id);
  const names=typeNamesFrom(catalog.types).map(name=>`<option ${name===current?.type_name?'selected':''}>${esc(name)}</option>`).join('');
  const fields=`<label>Name <input name="device_name" required maxlength="120" value="${esc(device.device_name)}"></label>
    <label>Room <select name="room_id">${rooms}</select></label>
    <label>Device type <select id="editTypeName">${names}</select></label>
    <label>Rated power (W) <select name="type_id" id="editTypePower"></select></label>`;
  const form=openEditor('Edit device',fields,(form,done,fail)=>
    mutate('/api/admin/device/'+id,'PUT',Object.fromEntries(new FormData(form)),result=>{done(result);go('adminDevices');},fail));
  const nameSelect=form.querySelector('#editTypeName');
  const powerSelect=form.querySelector('#editTypePower');
  const fillPowers=keep=>{powerSelect.innerHTML=wattChoices(catalog.types,nameSelect.value,keep?device.type_id:'');};
  nameSelect.onchange=()=>fillPowers(false);
  fillPowers(true);
}
function editDeviceType(id) {
  const type=state.adminDeviceCatalog.types.find(item=>item.type_id===id);
  const fields=`<label>Type name <input name="type_name" required maxlength="120" value="${esc(type?.type_name)}"></label>
    <label>Rated power (W) <input name="rated_power_w" type="number" min="0" step="any" required value="${type?.rated_power_w??''}"></label>`;
  const endpoint=id?'/api/admin/device-type/'+id:'/api/admin/device-types';
  openEditor(id?'Edit device type':'Add device type',fields,(form,done,fail)=>
    mutate(endpoint,id?'PUT':'POST',Object.fromEntries(new FormData(form)),result=>{done(result);go('adminDevices');},fail));
}
function deleteDeviceType(id){if(confirm('Delete this unused device type?'))mutate('/api/admin/device-type/'+id,'DELETE');}

async function adminScenes(){
  const data=await pageData('/api/admin/scenes');
  if(!data)return;
  const saved=state.adminSceneQuery||{name:'',home:'',status:''};
  const homes=data.homes.map(home=>`<option value="${home.home_id}">${esc(home.home_name)}</option>`).join('');
  const filters=`<div class="filters"><input id="sceneNameFilter" aria-label="Scene name" placeholder="Scene name">
    <select id="sceneHomeFilter" aria-label="Filter scenes by home"><option value="">All homes</option>${homes}</select>
    <select id="sceneStatusFilter" aria-label="Scene status"><option value="">All statuses</option>
      <option value="published">Published</option><option value="unpublished">Unpublished</option><option value="archived">Archived</option></select>
    <button id="searchScenes" type="button">Search</button>
    <button class="secondary" id="clearScenes" type="button">Clear</button></div><div id="sceneRows"></div>`;
  main.innerHTML=`<div class="pagehead"><h1>Scene templates</h1></div>${panel('Scenes',filters)}`;
  const name=document.getElementById('sceneNameFilter');
  const home=document.getElementById('sceneHomeFilter');
  const status=document.getElementById('sceneStatusFilter');
  name.value=saved.name;
  home.value=saved.home;
  status.value=saved.status;
  function applyScenes() {
    const current={name:name.value,home:home.value,status:status.value};
    state.adminSceneQuery=current;
    const nameQuery=current.name.trim().toLowerCase();
    const matched=data.scenes.filter(scene=>{
      const sceneStatus=scene.archived_at?'archived':scene.published?'published':'unpublished';
      return (!nameQuery || scene.scene_name.toLowerCase().includes(nameQuery)) &&
        (!current.home || String(scene.home_id)===String(current.home)) &&
        (!current.status || sceneStatus===current.status);
    });
    const searching=!!(nameQuery||current.home||current.status);
    const groups=matched.map(scene=>{
      const actions=scene.actions.map(action=>`<tr><td>${esc(action.device_name)}</td><td>${esc(action.room_name)}</td>
        <td>${esc(action.target_status)}</td></tr>`).join('');
      const publication=scene.archived_at?'<span class="tag">Archived</span>':
        `<label><input type="checkbox" ${scene.published?'checked':''} onchange="pubScene(${scene.scene_id},this)"> Published</label>`;
      return `<details class="device-group" ${searching?'open':''}><summary><b>${esc(scene.scene_name)}</b>
        <span class="muted">${esc(scene.home_name)} · ${scene.actions.length} actions</span></summary>
        <div class="table-scroll"><table><tr><th>Device</th><th>Room</th><th>Target</th></tr>${actions||
          '<tr><td colspan="3" class="muted">No device actions.</td></tr>'}</table></div>
        <div class="row"><span class="muted">Created by ${esc(scene.creator_name)}</span>
          <div class="inline-actions">${publication}</div></div></details>`;
    }).join('')||empty('No scenes match these filters.');
    document.getElementById('sceneRows').innerHTML=groups+`<p class="muted">${matched.length} of ${data.scenes.length} scenes</p>`;
  }
  document.getElementById('searchScenes').onclick=applyScenes;
  document.getElementById('clearScenes').onclick=()=>{name.value=home.value=status.value='';applyScenes();};
  applyScenes();
}
async function pubScene(id,input){
 const published=input.checked;
 input.disabled=true;
 if (!await mutate('/api/admin/scene/'+id,'PUT',{published},()=>{})) input.checked=!published;
 input.disabled=false;
}
async function adminConfig() {
  const data=await pageData('/api/admin/config');
  if(!data)return;
  const current=data.pricing.find(plan=>plan.active);
  const settings=new Map(data.settings.map(setting=>[setting.setting_key,setting.setting_value]));
  const thresholds=data.thresholds.map(threshold=>`<div class="row"><label>${esc(threshold.threshold_key)} (${esc(threshold.unit==='C'?'°C':threshold.unit)})
    <input id="th_${esc(threshold.threshold_key)}" type="number" step="any" style="width:92px" value="${threshold.threshold_value}"></label>
    <button class="secondary" data-key="${esc(threshold.threshold_key)}" onclick="saveThreshold(this.dataset.key)">Save</button></div>`).join('');
  const tariff=`<p>${current?esc(current.plan_name)+' · Effective '+esc(current.effective_from):'No active tariff'}</p>
    ${current?`<div class="table-scroll"><table><tr><th>Period</th><th>Time</th><th>¥/kWh</th></tr>
    ${current.periods.map(period=>`<tr><td>${esc(period.period_name)}</td>
      <td>${clockLabel(period.start_minute)}–${clockLabel(period.end_minute)}</td>
      <td>${number(period.price_per_kwh,6)}</td></tr>`).join('')}</table></div>`:''}
    <div class="energy-section"><button onclick="editTariff()">New tariff</button></div>`;
  state.currentTariff=current;
  const config=`<div class="row"><label>Site name <input id="siteName" value="${esc(settings.get('site_name'))}"></label>
    <button class="secondary" onclick="saveSetting('site_name',siteName.value)">Save name</button></div>
    <div class="row"><span><label><input id="maintenanceSwitch" type="checkbox" ${settings.get('maintenance_mode')==='true'?'checked':''}> Maintenance mode</label><br>
    <small class="muted">Pause resident changes while keeping sign-in, sign-out and viewing available.</small></span>
    <button class="secondary" onclick="saveSetting('maintenance_mode',maintenanceSwitch.checked)">Save mode</button></div>`;
  main.innerHTML=`<div class="pagehead"><h1>Alerts, thresholds and tariff</h1></div>
    <div class="grid twocol">${panel('Alert thresholds',thresholds+`<div class="energy-section">
      <button onclick="evaluateAlerts()">Evaluate stored readings</button></div>`)}${panel('Electricity tariff',tariff)}</div>
    <div class="energy-section">${panel('System settings',config)}</div>`;
}
function saveThreshold(key){mutate('/api/admin/threshold','PUT',{key,value:document.getElementById('th_'+key).value});}
function evaluateAlerts(){mutate('/api/admin/alerts/evaluate','POST',{},data=>showNotice(data.created+' alerts created.'));}
function clockLabel(minute) {
  return String(Math.floor(minute/60)).padStart(2,'0')+':'+String(minute%60).padStart(2,'0');
}
function editTariff() {
  const current=state.currentTariff;
  const form=openEditor('Publish tariff',`<label>Tariff name <input name="plan_name" required maxlength="120" value="${esc(current?.plan_name)}"></label>
    <p class="muted">Rates take effect today. Cover 00:00–24:00 without gaps. Split a period at midnight.</p>
    <div data-periods></div><button type="button" class="secondary" data-add-period>Add period</button>`,
    (form,done,fail)=>{
      const periods=[...form.querySelectorAll('[data-period]')].map(row=>Object.fromEntries(
        [...row.querySelectorAll('input')].map(input=>[input.name,input.value])));
      return mutate('/api/admin/pricing','PUT',{plan_name:form.elements.plan_name.value,periods},result=>{done(result);go('adminConfig');},fail);
    });
  function addPeriod(period={}) {
    const row=document.createElement('div');
    row.className='tariff-period';
    row.dataset.period='';
    row.innerHTML=`<label>Period <input name="period_name" required maxlength="60" value="${esc(period.period_name)}"></label>
      <label>Start <input name="start" required placeholder="00:00" value="${period.start_minute==null?'':clockLabel(period.start_minute)}"></label>
      <label>End <input name="end" required placeholder="24:00" value="${period.end_minute==null?'':clockLabel(period.end_minute)}"></label>
      <label>Rate (¥/kWh) <input name="price_per_kwh" required type="number" min="0" step="any" value="${period.price_per_kwh??''}"></label>
      <button type="button" class="danger">Remove period</button>`;
    row.querySelector('button').onclick=()=>row.remove();
    form.querySelector('[data-periods]').append(row);
  }
  (current?.periods?.length?current.periods:[{period_name:'All day',start_minute:0,end_minute:1440}]).forEach(addPeriod);
  form.querySelector('[data-add-period]').onclick=()=>addPeriod();
}
function saveSetting(key,value){mutate('/api/admin/setting','PUT',{key,value},()=>{
  loadSite().catch(error=>showNotice(error.message));
  go('adminConfig');
});}
async function adminLogs(){
 const data=await pageData('/api/admin/logs?page='+(state.logPage||1));
 if(!data)return;
 const entries=data.items.map(log=>`<tr><td>${esc(log.created_at)}</td><td>${esc(log.display_name)}</td>
   <td>${esc(log.action_type)}</td><td>${esc(log.target_table)} #${esc(log.target_id)}</td><td>${esc(log.details)}</td></tr>`).join('');
 main.innerHTML=`<div class="pagehead"><h1>System logs</h1></div>
   ${panel('Audit history',entries?`<table><tr><th>Time</th><th>Admin</th><th>Action</th><th>Target</th><th>Details</th></tr>
   ${entries}</table>${pager(data,'logPage')}`:'<p class="muted">No logs yet.</p>')}`;
}
function logPage(page){state.logPage=page;go('adminLogs');}
init();
