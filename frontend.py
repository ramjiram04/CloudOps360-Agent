import os

import httpx
from flask import Flask, jsonify, render_template_string, request


app = Flask(__name__)
API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000")
HTTP_CLIENT = httpx.Client(base_url=API_BASE_URL, timeout=httpx.Timeout(90, connect=10))

PAGE = r"""
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Cloud360 AI</title>
  <style>
    :root{--navy:#071426;--navy2:#0d2039;--blue:#2563eb;--blue2:#1d4ed8;--ink:#10213a;--muted:#64748b;--line:#dde5ef;--soft:#f4f7fb;--white:#fff;--green:#087a4b;--red:#b42318;--shadow:0 12px 35px rgba(15,35,65,.09)}
    *{box-sizing:border-box}html,body{height:100%}body{margin:0;font:14px/1.55 Inter,ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--ink);background:var(--white)}button,textarea{font:inherit}
    .app{height:100vh;display:grid;grid-template-columns:288px minmax(0,1fr)}
    .sidebar{background:linear-gradient(180deg,var(--navy),#091a30);color:#d8e5f7;display:flex;flex-direction:column;min-height:0;border-right:1px solid #172c49}
    .brand{height:72px;display:flex;align-items:center;gap:12px;padding:0 20px;border-bottom:1px solid #19304e}.brandmark{width:35px;height:35px;border-radius:10px;display:grid;place-items:center;background:linear-gradient(145deg,#3b82f6,#1d4ed8);font-weight:800;color:white;box-shadow:0 8px 20px #0005}.brand strong{display:block;color:#fff;font-size:17px}.brand small{color:#86a2c8}
    .new-chat{margin:16px;border:1px solid #345071;background:#122946;color:white;border-radius:10px;padding:11px 14px;display:flex;align-items:center;gap:10px;cursor:pointer;font-weight:650}.new-chat:hover{background:#193656}.new-chat span{font-size:20px;line-height:1}
    .history-head{padding:7px 18px 8px;display:flex;justify-content:space-between;align-items:center;color:#829cbd;text-transform:uppercase;letter-spacing:.09em;font-size:11px;font-weight:700}.history-head button{border:0;background:transparent;color:#829cbd;cursor:pointer;font-size:16px}
    .history{overflow:auto;padding:0 9px 18px;flex:1}.history-empty{padding:20px 12px;color:#7892b5;font-size:13px}.history-item{width:100%;border:0;background:transparent;color:#cbd9ec;text-align:left;padding:10px 11px;border-radius:9px;cursor:pointer;margin:2px 0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.history-item:hover,.history-item.active{background:#152f50;color:#fff}.history-item .time{display:block;color:#708aac;font-size:10px;margin-top:2px}
    .account{margin:10px 14px 15px;padding:12px;border-top:1px solid #1b3454;color:#8fa8c9;display:flex;gap:10px;align-items:center}.status-dot{width:8px;height:8px;border-radius:50%;background:#32d583;box-shadow:0 0 0 3px #32d58322}.account strong{display:block;color:#dce7f6;font-size:12px}.account small{font-size:11px}
    .workspace{min-width:0;display:grid;grid-template-rows:72px minmax(0,1fr);background:var(--soft)}
    .topbar{display:flex;align-items:center;justify-content:space-between;padding:0 28px;background:#fff;border-bottom:1px solid var(--line)}.title h1{font-size:17px;margin:0}.title p{margin:2px 0 0;color:var(--muted);font-size:12px}.poc{border:1px solid #b8ead3;background:#ebfaf3;color:var(--green);border-radius:999px;padding:6px 10px;font-size:11px;font-weight:700}
    .conversation{min-height:0;display:grid;grid-template-rows:minmax(0,1fr) auto}.messages{overflow:auto;padding:28px max(24px,calc((100% - 880px)/2)) 20px;scroll-behavior:smooth}.welcome{text-align:center;max-width:540px;margin:9vh auto 30px}.welcome-icon{width:52px;height:52px;margin:auto;display:grid;place-items:center;border-radius:15px;background:linear-gradient(145deg,#3b82f6,#1d4ed8);color:white;font-size:22px;font-weight:800;box-shadow:0 12px 30px #2563eb33}.welcome h2{font-size:24px;margin:18px 0 7px}.welcome p{color:var(--muted);margin:0}.suggestions{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:24px}.suggestions button{text-align:left;border:1px solid var(--line);background:#fff;border-radius:12px;padding:12px 14px;color:#334155;cursor:pointer}.suggestions button:hover{border-color:#9bbaf4;box-shadow:var(--shadow)}
    .row{display:flex;gap:11px;margin:18px 0;align-items:flex-start}.row.user{justify-content:flex-end}.avatar{width:30px;height:30px;border-radius:9px;display:grid;place-items:center;flex:0 0 auto;font-size:12px;font-weight:800}.row.assistant .avatar{background:#e7efff;color:#2458bd}.row.user .avatar{background:#dbe6f4;color:#314967;order:2}.bubble{max-width:min(78%,720px);padding:12px 15px;border-radius:14px;white-space:pre-wrap;overflow-wrap:anywhere}.assistant .message-body{width:min(92%,1000px)}.assistant .bubble{background:#fff;border:1px solid var(--line);border-top-left-radius:4px;box-shadow:0 3px 12px #17345d0a}.assistant .bubble.structured{width:100%;max-width:none;padding:0;overflow:hidden;white-space:normal}.message-intro{padding:14px 16px}.table-scroll{overflow-x:auto;border-top:1px solid var(--line)}.resource-table{width:100%;border-collapse:collapse;min-width:700px;font-size:13px}.resource-table th{padding:10px 13px;text-align:left;background:#f3f6fb;color:#52647c;font-size:11px;text-transform:uppercase;letter-spacing:.04em;border-bottom:1px solid var(--line);white-space:nowrap}.resource-table td{padding:11px 13px;border-bottom:1px solid #edf1f6;color:#263951;white-space:nowrap}.resource-table tbody tr:last-child td{border-bottom:0}.resource-table tbody tr:hover{background:#f8faff}.user .message-body{max-width:min(68%,720px)}.user .bubble{max-width:none;min-width:260px;background:var(--blue);color:#fff;border-top-right-radius:4px}.user .bubble.expanded{width:min(520px,58vw);min-width:360px}.user .timestamp{text-align:right}.timestamp{color:#94a3b8;font-size:10px;margin-top:4px}
    .thinking .bubble{display:flex;align-items:center;gap:8px;color:var(--muted)}.dots{display:flex;gap:4px}.dots i{width:6px;height:6px;border-radius:50%;background:#5e83c7;animation:pulse 1.15s infinite ease-in-out}.dots i:nth-child(2){animation-delay:.15s}.dots i:nth-child(3){animation-delay:.3s}@keyframes pulse{0%,80%,100%{opacity:.25;transform:translateY(0)}40%{opacity:1;transform:translateY(-3px)}}
    .workflow-card{background:#fff;border:1px solid #cfdcf0;border-left:4px solid var(--blue);border-radius:12px;padding:14px 15px;margin:10px 41px;box-shadow:0 5px 18px #17345d0c}.workflow-card strong{display:block;margin-bottom:4px}.workflow-card p{margin:3px 0;color:var(--muted)}.workflow-card a{color:var(--blue);font-weight:650;text-decoration:none}.actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}.actions button{border:0;border-radius:9px;padding:9px 13px;background:var(--blue);color:#fff;font-weight:700;cursor:pointer}.actions button:hover{background:var(--blue2)}.actions .reject{background:#fff;color:var(--red);border:1px solid #efc1bc}
    .composer-wrap{padding:12px max(24px,calc((100% - 880px)/2)) 18px;background:linear-gradient(0deg,var(--soft) 80%,transparent)}.composer{display:flex;align-items:flex-end;gap:10px;background:#fff;border:1px solid #cfd8e5;border-radius:15px;padding:9px 10px 9px 15px;box-shadow:var(--shadow)}.composer:focus-within{border-color:#7ea4ef;box-shadow:0 0 0 3px #2563eb13,var(--shadow)}.composer textarea{border:0;outline:0;resize:none;min-height:34px;max-height:130px;flex:1;padding:7px 0;color:var(--ink)}.send{width:40px;height:40px;border:0;border-radius:10px;background:var(--blue);color:#fff;cursor:pointer;font-size:18px}.send:disabled{opacity:.45;cursor:not-allowed}.hint{text-align:center;color:#94a3b8;font-size:10px;margin-top:7px}
    @media(max-width:780px){.app{grid-template-columns:1fr}.sidebar{display:none}.topbar{padding:0 18px}.messages,.composer-wrap{padding-left:16px;padding-right:16px}.bubble{max-width:88%}.user .message-body{max-width:88%}.user .bubble,.user .bubble.expanded{width:auto;min-width:min(260px,72vw)}.suggestions{grid-template-columns:1fr}.workflow-card{margin-left:0;margin-right:0}}
  </style>
</head>
<body>
<div class="app">
  <aside class="sidebar">
    <div class="brand"><div class="brandmark">C</div><div><strong>Cloud360 AI</strong><small>Cloud operations assistant</small></div></div>
    <button class="new-chat" onclick="newChat()"><span>+</span> New conversation</button>
    <div class="history-head"><span>Recent conversations</span><button title="Refresh" onclick="loadHistory()">&#8635;</button></div>
    <div id="history" class="history"><div class="history-empty">Loading conversations...</div></div>
    <div class="account"><span class="status-dot"></span><div><strong>AWS account</strong><small>351885858125 &middot; us-east-1</small></div></div>
  </aside>
  <main class="workspace">
    <header class="topbar"><div class="title"><h1 id="chatTitle">New conversation</h1><p>AWS operations and governed infrastructure provisioning</p></div><span class="poc">GOVERNED AWS POC</span></header>
    <section class="conversation">
      <div id="messages" class="messages"></div>
      <div class="composer-wrap"><div class="composer"><textarea id="input" rows="1" placeholder="Ask about AWS or describe infrastructure to provision..."></textarea><button id="sendButton" class="send" onclick="send()" aria-label="Send">&#8593;</button></div><div class="hint">Cloud360 can make mistakes. Review plans and estimated costs before approval.</div></div>
    </section>
  </main>
</div>
<script>
let conversationId=null,workflowId=null,workflowStatus=null,ec2Operation=null,busy=false;
const messages=document.getElementById('messages'),input=document.getElementById('input'),sendButton=document.getElementById('sendButton'),chatTitle=document.getElementById('chatTitle');
function welcome(){messages.innerHTML='<div class="welcome"><div class="welcome-icon">C</div><h2>How can I help with AWS?</h2><p>Inspect cloud resources or prepare governed Terraform changes using natural language.</p><div class="suggestions"><button onclick="useSuggestion(this)">How many EC2 instances are running?</button><button onclick="useSuggestion(this)">Show unattached EBS volumes</button><button onclick="useSuggestion(this)">List my S3 buckets</button><button onclick="useSuggestion(this)">Create a new EC2 instance</button></div></div>'}
function useSuggestion(button){input.value=button.textContent;input.focus()}
function renderMessage(bubble,text,role){const lines=String(text).split('\n');if(role==='user'&&(lines.length>1||String(text).length>70))bubble.classList.add('expanded');const tableStart=role==='assistant'?lines.findIndex(line=>line.includes(' | ')):-1;if(tableStart<0){bubble.textContent=text;return}const tableLines=lines.slice(tableStart).filter(line=>line.includes(' | '));if(tableLines.length<2){bubble.textContent=text;return}bubble.classList.add('structured');const intro=document.createElement('div');intro.className='message-intro';intro.textContent=lines.slice(0,tableStart).join('\n').trim();bubble.appendChild(intro);const scroll=document.createElement('div');scroll.className='table-scroll';const table=document.createElement('table');table.className='resource-table';const headers=tableLines[0].split(' | ');const thead=document.createElement('thead');const headRow=document.createElement('tr');for(const value of headers){const th=document.createElement('th');th.textContent=value;headRow.appendChild(th)}thead.appendChild(headRow);table.appendChild(thead);const tbody=document.createElement('tbody');for(const line of tableLines.slice(1)){const tr=document.createElement('tr');for(const value of line.split(' | ')){const td=document.createElement('td');td.textContent=value;tr.appendChild(td)}tbody.appendChild(tr)}table.appendChild(tbody);scroll.appendChild(table);bubble.appendChild(scroll)}
function add(text,role,time){document.querySelector('.welcome')?.remove();const row=document.createElement('div');row.className='row '+role;const avatar=document.createElement('div');avatar.className='avatar';avatar.textContent=role==='assistant'?'C':'You';const body=document.createElement('div');body.className='message-body';const bubble=document.createElement('div');bubble.className='bubble';renderMessage(bubble,text,role);body.appendChild(bubble);if(time){const stamp=document.createElement('div');stamp.className='timestamp';stamp.textContent=new Date(time).toLocaleString();body.appendChild(stamp)}row.append(avatar,body);messages.appendChild(row);messages.scrollTop=messages.scrollHeight;return row}
function thinking(show){document.getElementById('thinking')?.remove();if(!show)return;document.querySelector('.welcome')?.remove();const row=document.createElement('div');row.id='thinking';row.className='row assistant thinking';row.innerHTML='<div class="avatar">C</div><div class="bubble"><span>Cloud360 is working</span><span class="dots"><i></i><i></i><i></i></span></div>';messages.appendChild(row);messages.scrollTop=messages.scrollHeight}
function setBusy(value){busy=value;sendButton.disabled=value;input.disabled=value;thinking(value)}
function configurationText(data){const config=data&&data.configuration;if(!config)return'';const labels={ec2:'EC2 instance',ebs:'EBS volume',s3:'S3 bucket',efs:'EFS file system'};const lines=[];for(const [kind,items] of Object.entries(config)){for(const item of items||[]){const details=Object.entries(item).map(([key,value])=>key.replaceAll('_',' ')+' '+(Array.isArray(value)?value.join(', '):value)).join(', ');lines.push('- '+(labels[kind]||kind)+': '+details)}}const cost=data.preliminary_estimate&&data.preliminary_estimate.estimated_monthly_cost_usd;return lines.length?'\n\nProposed configuration:\n'+lines.join('\n')+(cost!=null?'\n\nApproximate monthly cost: $'+Number(cost).toFixed(2):''):''}
function renderWorkflow(data){document.getElementById('workflowCard')?.remove();if(!workflowId||!workflowStatus)return;const card=document.createElement('div');card.id='workflowCard';card.className='workflow-card';const label=String(workflowStatus).replaceAll('_',' ');card.innerHTML='<strong>Infrastructure workflow</strong><p>Status: '+label+'</p>';const github=data&&data.github;if(github&&github.pr_url){const link=document.createElement('a');link.href=github.pr_url;link.target='_blank';link.rel='noopener';link.textContent='Open pull request #'+github.pr_number;card.appendChild(link)}const controls=document.createElement('div');controls.className='actions';let actionLabel,endpoint;if(workflowStatus==='awaiting_merge_approval'){actionLabel='Approve PR merge';endpoint='approve-merge'}if(workflowStatus==='planning'){actionLabel='Check Terraform plan';endpoint='sync-plan'}if(workflowStatus==='awaiting_apply_approval'){actionLabel='Approve Terraform apply';endpoint='approve-apply'}if(workflowStatus==='applying'){actionLabel='Check deployment status';endpoint='sync-deployment'}if(actionLabel){const approve=document.createElement('button');approve.textContent=actionLabel;approve.onclick=()=>act(endpoint);controls.appendChild(approve);if(workflowStatus!=='applying'){const reject=document.createElement('button');reject.className='reject';reject.textContent='Reject';reject.onclick=()=>act('reject');controls.appendChild(reject)}}card.appendChild(controls);messages.appendChild(card);messages.scrollTop=messages.scrollHeight}
function renderEc2Operation(operation){document.getElementById('ec2OperationCard')?.remove();if(!operation)return;ec2Operation=operation;const card=document.createElement('div');card.id='ec2OperationCard';card.className='workflow-card';const target=operation.target||{},actionLabel=String(operation.action||'').replaceAll('_',' ');card.innerHTML='<strong>EC2 controlled operation</strong><p>Action: '+actionLabel.toUpperCase()+'</p><p>Instance: '+(target.name||'Unknown')+' ('+(target.instance_id||'Unknown')+')</p><p>Current state: '+(target.state||'Unknown')+'</p><p>Status: '+String(operation.status||'').replaceAll('_',' ')+'</p>';if(operation.status==='awaiting_confirmation'){const controls=document.createElement('div');controls.className='actions';const approve=document.createElement('button');approve.textContent='Confirm '+actionLabel;approve.onclick=()=>ec2Act('approve');const reject=document.createElement('button');reject.className='reject';reject.textContent='Cancel';reject.onclick=()=>ec2Act('reject');controls.append(approve,reject);card.appendChild(controls)}messages.appendChild(card);messages.scrollTop=messages.scrollHeight}
function planText(plan){const counts=plan.counts||{},logical=plan.logical_changes||[],logicalCounts=plan.logical_counts||{},cost=plan.estimated_monthly_cost_usd,shown=key=>Object.prototype.hasOwnProperty.call(logicalCounts,key)?logicalCounts[key]:(counts[key]||0);const componentTotal=(counts.create||0)+(counts.update||0)+(counts.replace||0)+(counts.delete||0);const resourceTotal=shown('create')+shown('update')+shown('replace')+shown('delete');let text='The Terraform plan is ready. It will create '+shown('create')+', update '+shown('update')+', replace '+shown('replace')+', and delete '+shown('delete')+' user-facing resource(s).';if(componentTotal!==resourceTotal&&resourceTotal>0)text+=' These resources contain '+componentTotal+' underlying AWS configuration components managed together by Terraform.';text+=cost!=null?' The estimated additional monthly cost is approximately $'+Number(cost).toFixed(2)+'.':' A cost estimate is currently unavailable.';if(plan.requires_destructive_warning)text+=' Warning: this plan contains deletion or replacement and must be reviewed carefully.';else text+=' No deletion or replacement is planned.';if(logical.length){text+='\n\nResource | Action | What will happen';for(const item of logical.slice(0,12)){text+='\n'+item.resource_type+' — '+item.name+' | '+item.action+' | '+item.details}if(logical.length>12)text+='\nAdditional resources | Review required | '+(logical.length-12)+' more resource changes are included in the saved plan'}text+='\n\nReview the resource details and estimated cost before approving Terraform apply.';return text}
function actionText(endpoint,d){if(endpoint==='approve-merge')return'The pull request was merged successfully. Jenkins is now preparing the Terraform plan.';if(endpoint==='sync-plan'&&d.status==='planning')return d.message||'Jenkins is still preparing the Terraform plan. Please check again shortly.';if(endpoint==='sync-plan'&&d.plan)return planText(d.plan);if(endpoint==='approve-apply')return'Terraform apply was approved. Jenkins is deploying the saved plan.';if(endpoint==='sync-deployment')return d.status==='completed'?'Deployment completed successfully.':'Deployment status: '+String(d.status).replaceAll('_',' ')+'.';if(endpoint==='reject')return d.status==='rollback_pr_open'?'The request was rejected and a rollback pull request was created for review.':'The request was cancelled.';return'Workflow status: '+String(d.status).replaceAll('_',' ')+'.'}
async function send(){const message=input.value.trim();if(!message||busy)return;add(message,'user');input.value='';resizeInput();setBusy(true);try{const r=await fetch('/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({conversation_id:conversationId,message})});const d=await r.json();thinking(false);if(!r.ok){add(d.detail||d.error||'The request could not be completed.','assistant');return}conversationId=d.conversation_id;workflowId=d.workflow_id||workflowId;workflowStatus=d.workflow_status||workflowStatus;add(d.message+configurationText(d.data),'assistant');renderWorkflow(d.data);renderEc2Operation(d.data&&d.data.ec2_operation);history.replaceState(null,'','/?conversation='+conversationId);await loadHistory()}catch(error){thinking(false);add('Cloud360 could not reach the backend. Please try again.','assistant')}finally{setBusy(false);input.focus()}}
async function act(endpoint){if(busy)return;setBusy(true);try{const r=await fetch('/workflow/'+workflowId+'/'+endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({approved_by:'poc-user'})});const d=await r.json();thinking(false);if(!r.ok){add(d.detail||d.error||'The workflow action failed.','assistant');return}workflowStatus=d.status;add(actionText(endpoint,d),'assistant');renderWorkflow(d)}finally{setBusy(false)}}
async function ec2Act(action){if(busy||!ec2Operation)return;setBusy(true);try{const r=await fetch('/ec2-operation/'+ec2Operation.id+'/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({approved_by:'poc-user'})});const d=await r.json();thinking(false);if(!r.ok){add(d.detail||d.error||'The EC2 operation failed.','assistant');return}ec2Operation.status=d.status;add(d.message,'assistant');renderEc2Operation(ec2Operation)}catch(error){thinking(false);add('Cloud360 could not complete the EC2 operation. Please try again.','assistant')}finally{setBusy(false)}}
async function loadHistory(){try{const r=await fetch('/conversations');const d=await r.json();if(!r.ok)throw new Error();const list=document.getElementById('history');list.innerHTML='';if(!d.conversations?.length){list.innerHTML='<div class="history-empty">No conversations yet</div>';return}for(const item of d.conversations){const button=document.createElement('button');button.className='history-item'+(item.id===conversationId?' active':'');button.textContent=item.title;const time=document.createElement('span');time.className='time';time.textContent=new Date(item.updated_at).toLocaleDateString();button.appendChild(time);button.onclick=()=>openConversation(item.id,item.title);list.appendChild(button)}}catch(error){document.getElementById('history').innerHTML='<div class="history-empty">History unavailable</div>'}}
async function openConversation(id,title){if(busy)return;setBusy(true);try{const r=await fetch('/conversations/'+id);const d=await r.json();if(!r.ok)throw new Error();conversationId=id;workflowId=d.workflow&&d.workflow.id;workflowStatus=d.workflow&&d.workflow.status;ec2Operation=d.ec2_operation;chatTitle.textContent=title||'Conversation';messages.innerHTML='';for(const item of d.messages)add(item.content,item.role,item.created_at);if(!d.messages.length)welcome();renderWorkflow(d.workflow);renderEc2Operation(d.ec2_operation);history.replaceState(null,'','/?conversation='+id);await loadHistory()}catch(error){messages.innerHTML='';add('This conversation could not be loaded.','assistant')}finally{setBusy(false)}}
function newChat(){if(busy)return;conversationId=null;workflowId=null;workflowStatus=null;ec2Operation=null;chatTitle.textContent='New conversation';history.replaceState(null,'','/');welcome();loadHistory();input.focus()}
function resizeInput(){input.style.height='auto';input.style.height=Math.min(input.scrollHeight,130)+'px'}
input.addEventListener('input',resizeInput);input.addEventListener('keydown',event=>{if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();send()}});
async function initialize(){welcome();await loadHistory();const params=new URLSearchParams(location.search);const conversation=params.get('conversation');if(conversation){const item=[...document.querySelectorAll('.history-item')].find(button=>button.onclick&&button.textContent);await openConversation(conversation,'Conversation')}const workflow=params.get('workflow');if(workflow&&!conversation){const r=await fetch('/workflow/'+workflow);const d=await r.json();if(r.ok){workflowId=workflow;workflowStatus=d.status;messages.innerHTML='';add('I resumed this infrastructure workflow. Its current status is '+String(d.status).replaceAll('_',' ')+'.'+configurationText(d),'assistant');renderWorkflow(d)}}}
initialize();
</script>
</body></html>
"""


@app.get("/")
def index():
    return render_template_string(PAGE)


@app.post("/chat")
def chat():
    try:
        response = HTTP_CLIENT.post("/api/chat", json=request.get_json())
        return jsonify(response.json()), response.status_code
    except httpx.HTTPError as exc:
        return jsonify(error=f"Backend unavailable: {exc}"), 502


@app.get("/conversations")
def conversations():
    try:
        response = HTTP_CLIENT.get("/api/conversations")
        return jsonify(response.json()), response.status_code
    except httpx.HTTPError as exc:
        return jsonify(error=f"Backend unavailable: {exc}"), 502


@app.get("/conversations/<conversation_id>")
def conversation(conversation_id: str):
    try:
        response = HTTP_CLIENT.get(f"/api/conversations/{conversation_id}")
        return jsonify(response.json()), response.status_code
    except httpx.HTTPError as exc:
        return jsonify(error=f"Backend unavailable: {exc}"), 502


@app.post("/workflow/<workflow_id>/<action>")
def workflow_action(workflow_id: str, action: str):
    allowed = {"approve-merge", "sync-plan", "approve-apply", "sync-deployment", "reject"}
    if action not in allowed:
        return jsonify(error="Unsupported action"), 404
    try:
        response = HTTP_CLIENT.post(f"/api/workflows/{workflow_id}/{action}", json=request.get_json() or {})
        return jsonify(response.json()), response.status_code
    except httpx.HTTPError as exc:
        return jsonify(error=f"Backend unavailable: {exc}"), 502


@app.post("/ec2-operation/<operation_id>/<action>")
def ec2_operation_action(operation_id: str, action: str):
    if action not in {"approve", "reject"}:
        return jsonify(error="Unsupported action"), 404
    try:
        response = HTTP_CLIENT.post(
            f"/api/ec2-operations/{operation_id}/{action}",
            json=request.get_json() or {},
        )
        return jsonify(response.json()), response.status_code
    except httpx.HTTPError as exc:
        return jsonify(error=f"Backend unavailable: {exc}"), 502


@app.get("/workflow/<workflow_id>")
def workflow_status(workflow_id: str):
    try:
        response = HTTP_CLIENT.get(f"/api/workflows/{workflow_id}")
        return jsonify(response.json()), response.status_code
    except httpx.HTTPError as exc:
        return jsonify(error=f"Backend unavailable: {exc}"), 502


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=os.getenv("APP_ENV") == "development")
