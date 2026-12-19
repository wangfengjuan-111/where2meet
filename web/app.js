const $ = id => document.getElementById(id)
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, ch =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[ch])
const icons = {
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
  sliders:'<path d="M3 7h4m4 0h10M3 17h10m4 0h4"/><circle cx="9" cy="7" r="2"/><circle cx="15" cy="17" r="2"/>',
  info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.2"/>',
  people:'<circle cx="9" cy="8" r="4"/><path d="M2 20q0-6 7-6t7 6M16 5a4 4 0 0 1 0 7m2 3q4 1 4 5"/>',
  search:'<circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/>',
  copy:'<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M15 5V4q0-2-2-2H5Q3 2 3 4v10q0 2 2 2"/>',
  pin:'<path d="M12 22Q4 14 4 10a8 8 0 1 1 16 0q0 4-8 12"/><circle cx="12" cy="10" r="3"/>',
  chart:'<path d="M4 4v16h16M8 14v2m5-7v7m5-11v11"/>'
}
const icon = (key,size=19) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.9">${icons[key]}</svg>`
document.querySelectorAll('[data-icon]').forEach(el=>el.innerHTML=icon(el.dataset.icon,el.dataset.icon==='info'?15:19))
const colors=['#00846c','#416dc0','#c26026','#8b56aa','#ad526d']
const mins = sec => +(sec/60).toFixed(1)
const clock = sec => {
  const m=Math.ceil(sec/60)
  return (m>=1440?'次日 ':'')+String(Math.floor(m/60)%24).padStart(2,'0')+':'+String(m%60).padStart(2,'0')
}
const letter = i => String.fromCharCode(i+65)
const dot = i => `<span class="circle" style="--tone:${colors[i%colors.length]}">${letter(i)}</span>`
const options = items => items.map(x=>`<option>${escapeHTML(x)}</option>`).join('')
let paused=false
let config, live=false, session='', replay='', result, preview, busy=false, labData
async function api(action,data={}){
  let response
  try{
    response=await fetch('/api/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})
  }catch{
    throw Error('连接本地选址服务失败。请确认 app.py 正在运行，再重试。')
  }
  const body=await response.json().catch(()=>{throw Error('本地服务返回异常（HTTP '+response.status+'），请重新打开选址网页。')})
  if(!response.ok) throw Error(body.error || '请求失败')
  // 旧进程仍可展示本机已启动的旧版，避免让用户误以为新筛选已生效。
  if(body.plans&&!body.excluded){
    body.excluded={rating:0,cost:0,unknown:0}
    for(const plan of body.plans)if(plan.cost==='')plan.cost=null
  }
  return body
}
function alertText(msg=''){
  $('alert').hidden=!msg
  $('alert').textContent=msg
}
function formMessage(message='',error=false){
  const el=$('formMessage')
  el.textContent=message
  el.hidden=!message
  el.classList.toggle('error',error)
}
function runLabel(){
  const label=!session?'核对出发地点（1/2）':result&&!result.certified?'继续搜索':'确认起点并开始搜索'
  $('run').querySelector('span').textContent=live?label:'重新计算'
}
async function perform(fn){
  if(busy)return
  busy=true
  alertText()
  const controls=[...document.querySelectorAll('button:enabled:not(#pause),input:enabled,select:enabled')]
  controls.forEach(el=>el.disabled=true)
  try{await fn()}catch(err){
    if(fn===submit||live&&!$('workspace').hidden){
      formMessage(err.message,true)
      $('formMessage').scrollIntoView({block:'nearest'})
    }else{
      alertText(err.message)
      $('alert').scrollIntoView({block:'nearest'})
    }
  }
  finally{
    busy=false
    controls.forEach(el=>el.disabled=false)
    runLabel()
  }
}
function members(){
  return [...$('people').children].map(el=>[...el.querySelectorAll('input')].map(x=>x.value))
}
function renderPeople(list){
  $('people').innerHTML=list.map(([name,time,limit],i)=>`
    <div class="person"><div class="pin">${dot(i)}<input aria-label="出发点 ${letter(i)}" maxlength="80" required placeholder="地址或站点" value="${escapeHTML(name)}" ${live?'':'readonly'}></div>
    <input aria-label="出发时刻 ${letter(i)}" type="time" required value="${time}">
    <input aria-label="单程上限 ${letter(i)}" type="number" required min="1" max="1440" value="${limit}">
    ${live&&list.length>2?`<button type="button" class="remove" data-index="${i}" aria-label="删除成员 ${letter(i)}">×</button>`:''}</div>`).join('')
  $('count').textContent=list.length
  $('add').disabled=list.length>=20
  $('people').querySelectorAll('button').forEach(btn=>btn.onclick=()=>{
    renderPeople(members().filter((_,i)=>i!==+btn.dataset.index));invalidate(true)
  })
}
function previewSchedule(){
  const form=formData(), list=members()
  const seconds=t=>t?Number(t.slice(0,2))*3600+Number(t.slice(3))*60:NaN
  const dates=form.times.map(seconds)
  const start=Math.min(...dates),last=Math.max(...dates)
  const deadline=form.deadline?seconds(form.deadline):Infinity
  const bounds=dates.map((d,i)=>Math.min(deadline,d+form.caps[i]*60))
  const end=Math.max(...bounds,last,start+60)
  const valid=dates.every(Number.isFinite)&&form.caps.every(n=>n>0&&n<=1440)
  let issue=''
  if(!valid)issue='请先填好每个人的出发时刻和单程上限。'
  else if(last>deadline)issue='最晚出发的人在到齐期限之后才能出发。请调整时间。'
  else if(form.wait!==null&&Math.min(...bounds)+form.wait*60<last)
    issue='即使最晚出发的人瞬间抵达，也有人会等得太久。请检查出发时刻和等候上限。'
  const checked=!!session
  $('output').innerHTML=`<div class="hero">
    <img src="/city.svg" alt=""><div class="tag">${icon('pin',15)}高德在线 · ${list.length} 人同行</div>
    <h1>${checked?'确认起点，开始选址':'从哪里出发？'}</h1>
    <p>${checked?'请核对每个匹配地址，选择正确的站点或入口。':'先填写城市和出发点，再核对同名地点。'}</p>
    <p style="margin:16px 0 24px">地点和规划时刻会发送至高德。<br>按总预算分批查询，支持暂停和续查。</p></div>
    <div class="card"><h2><i>${icon('clock')}</i>出发安排</h2>
    <p class="hint">色条从出发时刻延伸到个人最晚可接受的到达时刻，实际车程由路线查询确定。</p>
    ${issue?`<div class="notice">${issue}</div>`:list.map(([name,t],i)=>
    `<div class="row"><div class="member">${dot(i)}<b>${escapeHTML(name||'待填地点')}</b></div>
    <div class="track"><div class="bar" style="--tone:${colors[i%colors.length]};left:${100*(dates[i]-start)/(end-start)}%;width:${100*(bounds[i]-dates[i])/(end-start)}%">${(bounds[i]-dates[i])/(end-start)>.29?t+' 出发':''}</div></div><div class="arrive">最迟 ${clock(bounds[i])}</div></div>`).join('')}
    </div>`
  return issue
}
function invalidate(points=false){
  formMessage()
  $('form').querySelectorAll('[aria-invalid]').forEach(x=>x.removeAttribute('aria-invalid'))
  if(points){
    session=''
    $('matches').replaceChildren()
    runLabel()
  }
  result=null
  preview=null
  runLabel()
  $('output').innerHTML='<div class="card">出发条件已修改，点击「重新计算」查看推荐。</div>'
  $('status').replaceChildren()
  $('comparison').replaceChildren()
  $('tune').hidden=true
  if(live)previewSchedule()
}
const filterKeys=['minRating','minCost','maxCost']
function resetFilters(){
  filterKeys.forEach(id=>$(id).value='')
  $('includeUnknown').checked=false
}
function venueFields(){
  const values={includeUnknown:$('includeUnknown').checked}
  for(const id of filterKeys)values[id]=$(id).value===''?null:$(id).valueAsNumber
  return values
}
function price(p){
  return p.cost==null?'人均未知':'人均 ¥'+p.cost
}
function score(p){
  return p.rating==null?'暂无评分':'★ '+p.rating.toFixed(1)
}
function mapLink(p){
  if(!live||(!p.uid&&!p.location))return ''
  const params=p.uid?{poiid:p.uid}:{position:p.location,name:p.name}
  return 'https://uri.amap.com/marker?'+new URLSearchParams({...params,src:'meeting',callnative:'0'})
}
function venueDetails(p){
  const map=mapLink(p)
  const lines=[]
  function row(name,html){
    if(html)lines.push(`<dt>${name}</dt><dd>${html}</dd>`)
  }
  row('所在商圈',escapeHTML(p.area))
  row('今日营业',escapeHTML(p.hours))
  if(p.week&&p.week!==p.hours)row('每周营业',escapeHTML(p.week))
  if(p.tel){
    const phones=p.tel.split(/[;；]/).map(t=>t.trim()).filter(Boolean).map(t=>{
      const num=t.replace(/[\s()（）-]/g,'')
      return /^\+?\d{5,20}$/.test(num)?`<a href="tel:${num}">${escapeHTML(t)}</a>`:escapeHTML(t)
    })
    row('联系电话',phones.join('　'))
  }
  row('商家特色',escapeHTML(p.tag))
  const photos=(p.photos||[]).map((src,i)=>`<a href="${escapeHTML(src)}" target="_blank" rel="noopener noreferrer"><img alt="${escapeHTML(p.name)} · 照片 ${i+1}" src="${escapeHTML(src)}" loading="lazy" referrerpolicy="no-referrer"></a>`).join('')
  return `<section class="card venue"><div class="heading"><h2><i>${icon('pin')}</i>${live?'高德地图 · 商家信息':'商家信息 · 虚构示例'}</h2>
    ${map?`<a class="map-link" href="${escapeHTML(map)}" target="_blank" rel="noopener noreferrer">在高德地图查看 ↗</a>`:''}</div>
    ${lines.length?`<dl>${lines.join('')}</dl>`:'<p class="hint">暂无营业时间、电话或特色等更多信息。</p>'}
    <div class="gallery">${photos}</div>
    ${live?'<p class="hint">人均消费仅供参考，实际价格和营业时间以商家为准。</p>':''}</section>`
}
function excludedCount(r){
  return Object.values(r.excluded).reduce((a,b)=>a+b,0)
}
function filterReport(r){
  const {rating,cost,unknown}=r.excluded
  const count=excludedCount(r)
  if(!count)return ''
  const reasons=[rating&&'评分不足 '+rating,cost&&'人均不符 '+cost,unknown&&'缺少信息 '+unknown].filter(Boolean)
  return `<p class="filter-count">共 ${r.seen} 个地点，商家筛选后剩 ${r.seen-count} 个。已排除 ${count} 个（${reasons.join(' · ')}）。</p>`
}

function formData(){
  const list=members()
  return {...venueFields(),session,city:$('city').value,origins:list.map(r=>r[0]),keyword:$('keyword').value,
    category:$('category').value,date:$('date').value,deadline:$('deadline').value,
    wait:$('wait').value===''?null:+$('wait').value,
    times:list.map(r=>r[1]),caps:list.map(r=>+r[2]),strategy:$('strategy').value,
    indices:[...$('matches').querySelectorAll('select')].map(el=>el.selectedIndex),
    budget:+$('budget').value,slack:+$('epsilon').value}
}
async function setup(online){
  live=online
  document.body.classList.toggle('online',live)
  $('demo').classList.toggle('on',!live)
  $('live').classList.toggle('on',live)
  $('city').readOnly=$('keyword').readOnly=!live
  $('city').value=live?'':'澄湾市'
  $('keyword').value=live?'':'火锅店'
  $('date').value=config.date
  $('date').min=config.date
  $('category').selectedIndex=$('strategy').selectedIndex=0
  resetFilters()
  $('budget').value=40
  $('deadline').value=live?'':'19:00'
  $('wait').value=''
  $('epsilon').value=0
  renderPeople(config.starts.map((x,i)=>[live?'':x,live?'18:00':['18:00','18:10','18:30'][i],60]))
  invalidate(true)
  showLab(false)
  if(!live) await calculate('demo')
  else if(!config.configured)alertText('尚未配置高德 Web 服务 Key。请填写 config/amap.local.toml 后刷新。')
}
function validateForm(){
  const problems=[]
  function check(input,message,missing=false){
    input.removeAttribute('aria-invalid')
    if(missing||!input.validity.valid){
      input.setAttribute('aria-invalid','true')
      if(input.closest('#advanced'))$('advanced').open=true
      problems.push(message)
    }
  }
  if(live){
    check($('budget'),'累计请求上限须为 1 至 500 的整数')
    check($('city'),'请输入所在城市',!$('city').value.trim())
    $('people').querySelectorAll('.pin input').forEach((input,i)=>{
      check(input,'请填写成员 '+letter(i)+' 的出发点，或移除该成员',!input.value.trim())
    })
  }
  const {minCost,maxCost}=venueFields()
  check($('minRating'),'最低评分请输入 0 至 5，保留一位小数')
  check($('minCost'),'人均下限请输入非负金额，最多两位小数')
  check($('maxCost'),'人均上限请输入非负金额，最多两位小数')
  if(minCost!=null&&maxCost!=null&&minCost>maxCost){
    $('maxCost').setAttribute('aria-invalid','true')
    problems.push('人均上限不能低于下限')
  }
  if(!live||session){
    if(live){
      check($('keyword'),'请填写「想去哪儿」或选择场所类别',!$('keyword').value.trim()&&!$('category').selectedIndex)
      check($('date'),'请选择今天或之后的出发日期')
    }
    $('people').querySelectorAll('.person').forEach((row,i)=>{
      check(row.querySelector('[type=time]'),'请填写成员 '+letter(i)+' 的出发时刻')
      check(row.querySelector('[type=number]'),'成员 '+letter(i)+' 的单程上限须为 1 至 1440 的整数')
    })
    check($('deadline'),'请填写完整的到齐时间，或清空该项')
    check($('wait'),'最长等候须为 0 至 1440 的整数，或留空')
  }
  if(problems.length){
    formMessage(problems.join('。')+'。',true)
    $('formMessage').scrollIntoView({block:'nearest'})
    return false
  }
  return true
}
async function submit(){
  formMessage()
  if(!live)return calculate('demo')
  if(session){
    if(result&&!result.certified){
      if(result.spent>=+$('budget').value){
        $('advanced').open=true
        throw Error('累计已用 '+result.spent+' 次。请提高总上限，再点「继续搜索」。')
      }
      return calculate('continue')
    }
    const problem=previewSchedule()
    if(problem)throw Error(problem)
    return calculate('start')
  }
  $('run').querySelector('span').textContent='正在匹配…'
  formMessage('正在向高德核对城市与出发点，请稍候…')
  const data=await api('lookup',formData())
  session=data.session
  previewSchedule()
  $('matches').innerHTML=`<div class="line"></div><b>${escapeHTML(data.city)} · 核对同名地点</b><p class="hint">匹配已用 ${data.setup} 次，计入累计预算。</p>`+
    data.options.map((items,i)=>`<label>成员 ${letter(i)}<select>${options(items)}</select></label>`).join('')
  formMessage('起点已匹配。请核对地址，填写想去的地方或选择类别，再点「确认起点并开始搜索」。')
  $('matches').scrollIntoView({block:'center'})
}
function summary(r){
  if(r.issue)return r.issue+' 已保留进度。'
  if(r.seen&&excludedCount(r)===r.seen)return '已检索到的地点均未通过商家筛选。'
  if(r.certified)return r.plans.length?'当前容忍度下，已证明在本次分页候选中最优。':'本次分页候选中无可行方案。'
  const reason=r.exhausted?'仍有待核实的候选。':'尚未确认分页结束。'
  return (r.plans.length?'当前推荐尚未证明最优。':'暂未找到可行方案。')+reason
}
$('pause').onclick=()=>{
  paused=true
  $('pause').textContent='本批结束后暂停…'
}
function updateStatus(){
  const r=result
  if(!live||!r){$('status').replaceChildren();return}
  const limit=+$('budget').value
  const blocked=r.spent>=limit
  const searching=!$('running').hidden
  const button=(searching||r.certified)?'':`<button id="more" class="link">${blocked?'调整上限后续查':'继续搜索 →'}</button>`
  $('status').innerHTML=`<strong>${r.spent} / ${limit} 次请求</strong> · 含匹配 ${r.setup} 次 · ${r.pages} 页 · 发现 ${r.seen} 个 · 商家筛选后 ${r.seen-excludedCount(r)} 个 · 待查 ${r.pending} 个 · 按到齐时间暂缓 ${r.deferred} 个<br>${escapeHTML(summary(r))}${button}`
  if($('more'))$('more').onclick=()=>{
    if(blocked||!$('budget').validity.valid){
      $('advanced').open=true
      $('budget').focus()
      formMessage('累计已用 '+r.spent+' 次。请提高总上限，再点「继续搜索」。',true)
    }else perform(()=>calculate('continue'))
  }
}
async function calculate(action){
  const form=formData()
  preview=null
  if(!live||action==='rank'){
    result=await api(action,form)
    render()
    if(live)formMessage(summary(result))
    else $('output').scrollIntoView({block:'start'})
    return
  }
  if(action==='start'){
    replay=''
    result=null
    $('comparison').replaceChildren()
    $('tune').hidden=true
    $('status').replaceChildren()
  }
  paused=false
  const running=$('running')
  running.hidden=false
  $('pause').textContent='暂停搜索'
  $('run').querySelector('span').textContent='查询中…'
  running.querySelector('span').textContent='正在检索候选地点与公交路线…'
  formMessage('查询中，累计预算 '+form.budget+' 次，结果将分批显示。')
  running.scrollIntoView({block:'start'})
  try{
    // 按小批量更新结果。服务器另外执行会话总上限，丢失响应也不会重置配额。
    do{
      const previous=result?.spent
      const step=action==='start'?Math.min(6,form.origins.length+1):5
      result=await api(action,{...form,step})
      action='continue'
      if(result.replay)replay=session
      if(result.issue||result.certified||!result.remaining||paused||result.spent===previous)break
      running.querySelector('span').textContent='搜索中 · 已用 '+result.spent+' 次 · 已找到 '+result.plans.length+' 个可行地点'
      if(result.plans.length)render()
      else updateStatus()
    }while(!paused)
    formMessage((paused&&!result.certified?'已暂停。':'')+summary(result),!!result.issue)
  }finally{
    running.hidden=true
    render()
  }
}
function render(){
  const r=result
  updateStatus()
  if(!r)return
  const plans=r.plans,best=plans.find(p=>p.best),p=preview??best
  const time=s=>clock(s+r.base)
  $('tune').hidden=!best
  $('epsValue').textContent=$('epsilon').value+' 分钟'
  if(best){
    const first=plans[0],delta=best.latest-first.latest
    const next=plans.find(x=>x.front&&x.total<best.total)
    $('advice').textContent=(delta?`比最早方案晚 ${mins(delta)} 分钟到齐，全员少坐 ${mins(first.total-best.total)} 分钟车。`:`最早可在 ${time(first.latest)} 到齐。`)+
      (next?` 放宽至 ${Math.ceil((next.latest-first.latest)/60)} 分钟，可再省 ${mins(best.total-next.total)} 人分钟。`:' 已达到当前已核实方案中的最低总车程。')
    const lines=r.names.map((n,i)=>`${letter(i)} · ${n}　${time(r.offsets[i])} 出发 → ${time(r.offsets[i]+p.times[i])} 到达`)
    $('output').innerHTML=`
      <div class="hero"><img src="/city.svg" alt="">
      <div class="tag">${icon('pin',15)}${preview?'备选预览':(r.certified?'推荐地点':'当前推荐')} · ${plans.length} 个已验证可行</div>
      <button class="copy" id="copy">${icon('copy',15)}复制安排</button>
      <h1>${escapeHTML(p.name)}</h1>
      <div class="venue-badges"><span class="${p.rating==null?'absent':'star'}">${score(p)}</span><span class="${p.cost==null?'absent':''}">${price(p)}</span></div>
      <p class="address">${escapeHTML(p.address||'暂无详细地址')}</p>
      <div class="metrics"><div><span>全员到齐</span><b>${time(p.latest)}</b></div><div><span>全员总车程</span><b>${mins(p.total)}</b><small>人分钟</small></div><div><span>最长单程</span><b>${mins(p.worst)}</b><small>分钟</small></div></div>
      ${preview?'<button class="link" id="backBest">← 返回推荐方案</button>':''}
      </div>
      ${venueDetails(p)}
      <div class="card"><div class="heading"><h2><i>${icon('clock')}</i>到达时间线</h2><div class="inline"><span class="legend">在途</span><span class="legend wait">等候</span></div></div>
      <div class="timeline">${r.names.map((n,i)=>{
        const start=r.offsets[i],trip=p.times[i],wait=p.latest-start-trip,w=p.latest||1
        return `<div class="row"><div class="member">${dot(i)}<b title="${escapeHTML(n)}">${escapeHTML(n)}</b></div>
        <div class="track" title="${escapeHTML(lines[i])} · ${mins(trip)} 分钟">
        <div class="bar" style="--tone:${colors[i%colors.length]};left:${100*start/w}%;width:${100*trip/w}%">${trip/w>.27?mins(trip)+' 分钟':''}</div>
        <div class="waitbar" style="right:0;width:${100*wait/w}%"></div></div>
        <div class="arrive"><strong>${time(start+trip)}</strong><small>${wait?'等 '+mins(wait)+' 分':'到齐'}</small></div></div>`}).join('')}
      <div class="row"><div></div><div class="axis"><span>${time(0)}</span><span>${time(p.latest)}</span></div><div></div></div></div>
      ${live?`<details><summary>查看个人路线、步行与票价</summary>${lines.map((x,i)=>`<p><b>${escapeHTML(x)}</b><br>${mins(p.times[i])} 分钟 · ${p.walk[i]===null?'步行未知':'步行 '+p.walk[i]+' 米'} · ${p.fare[i]===null?'票价未知':'¥'+p.fare[i]}<br>${p.legs[i].map(escapeHTML).join('<br>')}</p>`).join('')}<p class="hint">来自高德地图。到达时刻向上取整至分钟，营业信息仅供参考。</p></details>`:''}
      </div>`
    $('output').querySelectorAll('.gallery img').forEach(img=>{
      img.onerror=()=>img.parentElement?.remove()
    })
    if($('backBest'))$('backBest').onclick=()=>{preview=null;render()}
    $('copy').onclick=async()=>{
      const text=[live?r.date:'虚构算例',p.name+' '+p.address,[score(p),price(p)].join(' · '),time(p.latest)+' 到齐',...lines,mapLink(p)].filter(Boolean).join('\n')
      try{await navigator.clipboard.writeText(text);$('copy').textContent='已复制 ✓'}
      catch{window.prompt('复制聚会安排',text)}
    }
  }else{
    const filtered=r.seen>0&&excludedCount(r)===r.seen
    const explanation=filtered?'已检索到的地点均未通过商家筛选。试试降低最低评分、放宽人均范围或保留信息不全的地点。'
      :!r.seen&&r.exhausted?'没有匹配的地点，请尝试其他关键词或类别。'
      :r.pending||!r.exhausted?'尚未找到符合所有条件的地点，可以继续搜索。'
      :'通过商家筛选的地点都未满足出行要求，请查看未入选原因。'
    $('output').innerHTML=`<div class="notice">${explanation}${filtered?' <button class="link" id="adjustFilters">调整筛选 →</button>':''}</div>`
    if($('adjustFilters'))$('adjustFilters').onclick=()=>$('preferences').scrollIntoView({block:'center'})

  }
  $('comparison').innerHTML=`<div class="card"><div class="heading"><h2><i>${icon('chart')}</i>候选地点比较</h2><span class="note">${plans.filter(p=>p.front).length} 个帕累托方案</span></div>
  ${filterReport(r)}
  ${best?`<div class="scroll"><table><thead><tr><th>地点 · 点击预览</th><th>评分</th><th>人均 / 元</th>${r.names.map((_,i)=>`<th>${letter(i)}</th>`).join('')}<th>到齐</th><th>总车程</th><th>前沿</th></tr></thead><tbody>
  ${plans.map((x,i)=>`<tr class="${x.best?'chosen':''}"><td><button data-id="${i}">${escapeHTML(x.name)}</button>${x.best?' · 推荐':''}</td><td>${x.rating==null?'—':x.rating.toFixed(1)}</td><td>${x.cost??'—'}</td>${x.times.map(t=>`<td>${mins(t)}</td>`).join('')}<td>${time(x.latest)}</td><td>${mins(x.total)}</td><td>${x.front?'✓':'—'}</td></tr>`).join('')}
  </tbody></table></div><p class="hint">车程以分钟计。前沿上的方案无法在不牺牲另一个目标的同时改善到齐时间或总车程。</p>`:''}
  ${r.reasons.length?`<details><summary>未入选 · 超时 ${r.over}　等候过久 ${r.waiting}　缺少路线 ${r.missing}　提前剪枝 ${r.pruned}</summary>${r.reasons.map(x=>`<p>${escapeHTML(x)}</p>`).join('')}</details>`:''}</div>`
  $('comparison').querySelectorAll('button').forEach(btn=>btn.onclick=()=>{
    preview=plans[+btn.dataset.id]===best?null:plans[+btn.dataset.id];render();$('output').scrollIntoView({behavior:'smooth'})
  })
}
function showLab(visible){
  $('workspace').hidden=visible
  $('experiment').hidden=!visible
  $('planner').classList.toggle('active',!visible)
  $('lab').classList.toggle('active',visible)
}
async function experiment(real=false){
  showLab(true)
  $('labBody').textContent='正在回放…'
  labData=await api('experiment',{slack:5,session:real?replay:''})
  const budgets=[...new Set(labData.map(r=>r.budget))]
  $('labBody').innerHTML=`<div class="heading"><h2>最优方案命中率</h2><select aria-label="实验数据" id="source"><option>模拟矩阵 · 30 组</option>${replay?'<option>高德矩阵 · 本次搜索</option>':''}</select></div>
  <p class="hint">${real?'已完成的在线搜索，仅回放一次。':'每组 4 人、80 个地点，随机种子 42 至 71。'} 统一放宽 5 分钟。命中指推荐方案的到齐和总车程都与完整矩阵的最优值一致。预算含城市与起点匹配。</p>
  <div class="scroll"><svg viewBox="0 0 860 307" role="img" aria-label="各策略随预算变化的最优方案命中率">
  ${[0,25,50,75,100].map(v=>`<path d="M55 ${230-2*v}h770" stroke="#deeae6"/><text x="46" y="${234-2*v}" text-anchor="end">${v}%</text>`).join('')}
  ${budgets.map((v,i)=>`<text x="${55+770*i/Math.max(1,budgets.length-1)}" y="253" text-anchor="middle">${v}</text>`).join('')}
  ${Object.entries(config.strategies).map(([k,label],j)=>{
    const points=labData.filter(r=>r.strategy===k).map((r,i)=>r.exact===null?null:[55+770*i/Math.max(1,budgets.length-1),230-2*r.exact]).filter(Boolean)
    return `<g fill="${colors[j]}"><polyline points="${points.join(' ')}" stroke="${colors[j]}" stroke-width="3" fill="none"/>${points.map(([x,y])=>`<circle cx="${x}" cy="${y}" r="4"/>`).join('')}<text x="${18+j*170}" y="295" font-size="13">●  ${label}</text></g>`
  }).join('')}</svg></div>
  <div class="heading"><h3>按累计预算比较</h3><select id="cap" aria-label="实验累计预算">${budgets.map(b=>`<option value="${b}" ${b===40?'selected':''}>${b} 次请求</option>`).join('')}</select></div>
  <div class="scroll" id="labTable"></div>
  <p class="hint">横轴为累计请求预算，等距显示各档。证明率表示仅凭当时已查数据和安全下界就能确定最优的比例。到齐差距取已找到可行解的场景均值。总车程差距仅统计进入完整矩阵最早到齐时间 + 5 分钟范围的场景，括号为样本数。无可比项记为 —。</p>
  <p class="hint">顺序枚举查完每条路线。随机和距离优先在超时或无路线时提前停止。帕累托策略排除目标下界受支配的地点。跨页策略还暂缓到齐过晚的地点，证明当前容忍度下最优即停止，因此不一定搜齐完整前沿。在线完整矩阵需选择顺序枚举并搜索至结束。</p>`
  $('source').selectedIndex=real?1:0
  $('source').onchange=()=>perform(()=>experiment($('source').selectedIndex===1))
  $('cap').onchange=()=>{
    const n=(v,s='')=>v==null?'—':v.toFixed(1)+s
    $('labTable').innerHTML=`<table><thead><tr><th>策略</th><th>平均请求</th><th>最优命中</th><th>证明率</th><th>可行发现率</th><th>前沿覆盖</th><th>到齐差距 / 分</th><th>进入范围</th><th>总车程差距 / 人分钟</th></tr></thead><tbody>${labData.filter(r=>r.budget===+$('cap').value).map(r=>`<tr><td>${config.strategies[r.strategy]}</td><td>${n(r.calls)}</td><td>${n(r.exact,'%')}</td><td>${n(r.certified,'%')}</td><td>${n(r.success,'%')}</td><td>${n(r.coverage,'%')}</td><td>${n(r.gap,' ('+r.gap_n+')')}</td><td>${n(r.hit,'%')}</td><td>${n(r.loss,' ('+r.loss_n+')')}</td></tr>`).join('')}</tbody></table>`
  }
  $('cap').onchange()
}
$('clearFilters').onclick=()=>{
  resetFilters()
  invalidate()
  $('minRating').focus()
}
$('reset').onclick=()=>perform(()=>setup(live))
$('demo').onclick=()=>perform(()=>setup(false))
$('live').onclick=()=>perform(()=>setup(true))
$('lab').onclick=()=>perform(()=>experiment())
$('planner').onclick=()=>showLab(false)
$('add').onclick=()=>{renderPeople([...members(),['','18:00',60]]);invalidate(true)}
$('form').oninput=e=>{
  if(e.target.id==='budget'){updateStatus();return}
  invalidate(e.target.id==='city'||e.target.closest('.pin'))
}
$('form').onsubmit=e=>{
  e.preventDefault()
  if(!busy&&validateForm())perform(submit)
}
$('epsilon').oninput=()=>{$('epsValue').textContent=$('epsilon').value+' 分钟'}
$('epsilon').onchange=()=>perform(()=>calculate(live?'rank':'demo'))
perform(async()=>{
  config=await api('config')
  if(!config.venue_filters){
    $('preferences').hidden=true
    $('live').hidden=$('lab').hidden=!config.strategies.adaptive
    alertText('此页面连接的是旧版服务。请在 http://127.0.0.1:8767/ 打开商家筛选版，或重启 app.py。')
  }
  $('category').innerHTML=options(config.categories)
  $('strategy').innerHTML=Object.entries(config.strategies).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')
  await setup(false)
})
