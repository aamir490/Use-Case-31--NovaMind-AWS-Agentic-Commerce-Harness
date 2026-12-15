import React,{useEffect,useRef,useState}from'react';
import{createRoot}from'react-dom/client';
import{Activity,ArrowUpRight,Box,CheckCircle2,CircleHelp,LockKeyhole,Menu,PanelLeftClose,PanelLeftOpen,LogOut,ArrowLeft,MessageSquare,PackageSearch,Shield,ShoppingBag,UserRound,XCircle}from'lucide-react';
import{api,pollJob,type Job}from'./api';
import{waitForDelay}from'./wait';
import{WorkspaceRefreshButton,ProductSearchLoading,ProductSkeletonCard,AgentWorkingPanel,type RefreshState}from'./Working';
import'./working.css';
import{IdentityGate,IdentityPage,type IdentityRole}from'./Identity';
import'./identity.css';
import'./style.css';
import'./ocean.css';
import'./theme.css';
import'./midnight.css';
import'./catalog.css';
import{CatalogFilters,CatalogResults,CatalogPreview,catalogPath,catalogNotice,readCatalog,filterError,defaultFilters,type Filters,type Product,type CatalogResult}from'./Catalog';
import{NovaResponse,ResponsePreview}from'./NovaResponse';
import{ConversationPanel,ConversationTurns,readDetail,type Detail,type Thread,type Turn}from'./Conversations';
import'./conversations.css';
import{ThemeToggle,useTheme}from'./Theme';
import{Brand,Landing,SocialLinks}from'./Landing';
import{AdminOperations}from'./AdminOperations';
import{SecurityGovernance}from'./SecurityGovernance';
import{SupportStudio,OrderEvidence,ReturnHistory}from'./SupportStudio';
// The analytics workspace and its chart engine are loaded only when selected.
const Observability=React.lazy(()=>import('./Observability').then(module=>({default:module.Observability})));
class ObservabilityBoundary extends React.Component<{children:React.ReactNode},{failed:boolean}>{
 state={failed:false};
 static getDerivedStateFromError(){return {failed:true};}
 render(){return this.state.failed?<div className="nm-preview-info" role="alert">Analytics could not be loaded. Other workspaces remain available. <button type="button" className="nm-refresh-btn" onClick={()=>window.location.reload()}>Reload application</button></div>:this.props.children;}
}
type Role='Customer'|'Admin';type View='Shopping Studio'|'Support Studio'|'Admin Operations'|'Security & Governance'|'Observability & FinOps';
type Order={name:string;created_at:string;fulfillment_status:string;financial_status:string|null;total:{amount:string|null;currency:string|null};line_items:{id:string;title:string;quantity:number}[]};
type Approval={return_id:string;order_name:string;status:string;reason:string;created_at:number};
type Metric={created_at:number;duration_ms:number;status:string;input_tokens?:number;output_tokens?:number};
type LoadState={kind:'idle'|'loading'|'ready'|'error';message?:string};
const initialLoad:LoadState={kind:'idle'};
function LoadMessage({state}:{state:LoadState}){
 if(state.kind==='error'&&state.message==='Local design preview: backend requests are disabled.')return <p role="status" className="nm-preview-info">Local design preview · live information is not requested.</p>;
 if(state.kind==='error')return <p role="alert" className="error">{state.message}</p>;
 if(state.kind==='loading'||state.kind==='idle')return <p role="status">Loading…</p>;
 return null;
}
async function loadItems<T>(path:string,token:string,signal:AbortSignal,setItems:(items:T[])=>void,setState:(state:LoadState)=>void){
 setState({kind:'loading'});
 try{
  const result=await api<{items:T[]}>(path,token,{signal});
  if(!Array.isArray(result.items))throw new Error('Unexpected data response.');
  if(!signal.aborted){setItems(result.items);setState({kind:'ready'});return true;}return false;
 }catch(e){
  if(!signal.aborted){setItems([]);setState({kind:'error',message:e instanceof Error?e.message:'Data unavailable'});}return false;
 }
}
const views:View[]=['Shopping Studio','Support Studio','Admin Operations','Security & Governance','Observability & FinOps'];
export function App(){
 const preview=import.meta.env.VITE_LANDING_PREVIEW==='true'&&(import.meta.env.DEV||import.meta.env.MODE==='phase08c1-preview');
 const demo=preview||import.meta.env.VITE_LOCAL_DEMO==='true';
 const [authPreview,setAuthPreview]=useState(()=>preview&&new URL(location.href).searchParams.get('auth-preview')==='1'),[previewLaunch,setPreviewLaunch]=useState(false);
 if(preview&&authPreview)return <IdentityPage preview onContinue={()=>{setPreviewLaunch(true);setAuthPreview(false);}} onBack={()=>{setPreviewLaunch(false);setAuthPreview(false);}}/>;
 if(demo)return <Workspace initialPreviewEntered={previewLaunch} onAuthPreview={preview?()=>setAuthPreview(true):undefined}/>;
 return <IdentityGate renderWorkspace={(session,onSignOut)=><Workspace session={session} onSignOut={onSignOut}/>}/>;
}
function Workspace({session,onSignOut,onAuthPreview,initialPreviewEntered=false}:{session?:{token:string;role:IdentityRole};onSignOut?:()=>void;onAuthPreview?:()=>void;initialPreviewEntered?:boolean}){
 const theme=useTheme();
 const preview=import.meta.env.VITE_LANDING_PREVIEW==='true'&&(import.meta.env.DEV||import.meta.env.MODE==='phase08c1-preview');
 const demo=preview||import.meta.env.VITE_LOCAL_DEMO==='true';
 const[previewEntered,setPreviewEntered]=useState(initialPreviewEntered),[collapsed,setCollapsed]=useState(false),[mobileOpen,setMobileOpen]=useState(false);
 useEffect(()=>{if(!mobileOpen)return;const close=(e:KeyboardEvent)=>{if(e.key==='Escape')setMobileOpen(false);};window.addEventListener('keydown',close);return()=>window.removeEventListener('keydown',close);},[mobileOpen]);
 const[role,setRole]=useState<Role>(session?.role??'Customer'),[view,setView]=useState<View>('Shopping Studio'),[token,setToken]=useState(session?.token??''),[prompt,setPrompt]=useState(''),[job,setJob]=useState<Job>(),[busy,setBusy]=useState(false),[pageErrors,setPageErrors]=useState<Partial<Record<View,string>>>({});
 const error=pageErrors[view]??'';
 function setError(message:string){setPageErrors(previous=>({...previous,[view]:message}));}
 function navigate(next:View){setPageErrors(previous=>({...previous,[next]:''}));setView(next);setMobileOpen(false);}
 const[query,setQuery]=useState(''),[products,setProducts]=useState<Product[]>([]),[searching,setSearching]=useState(false);
 const [filters,setFilters]=useState<Filters>({...defaultFilters}),[productTypes,setProductTypes]=useState<string[]>([]);
 function applyCatalog(result:CatalogResult){const r=readCatalog(result);setProducts(r.items);setProductTypes(old=>Array.from(new Set([...old,...(Array.isArray(r.product_types)?r.product_types:[])])));setSearchNotice(catalogNotice(r));}
 const[orders,setOrders]=useState<Order[]>([]),[returns,setReturns]=useState<Record<string,unknown>[]>([]),[orderName,setOrderName]=useState(''),[lineId,setLineId]=useState(''),[reason,setReason]=useState(''),[proposal,setProposal]=useState<Record<string,unknown>>();
 const[proposalBusy,setProposalBusy]=useState(false),[confirmBusy,setConfirmBusy]=useState(false),[decisionBusy,setDecisionBusy]=useState<string>(),[successMessage,setSuccessMessage]=useState('');
 const[ordersLoad,setOrdersLoad]=useState<LoadState>(initialLoad),[returnsLoad,setReturnsLoad]=useState<LoadState>(initialLoad),[supportRefresh,setSupportRefresh]=useState(0);
 const[approvals,setApprovals]=useState<Approval[]>([]),[metrics,setMetrics]=useState<Metric[]>([]);
 const[approvalsLoad,setApprovalsLoad]=useState<LoadState>(initialLoad),[metricsLoad,setMetricsLoad]=useState<LoadState>(initialLoad),[adminRefresh,setAdminRefresh]=useState(0);
 const pollController=useRef<AbortController|undefined>(undefined);
 const searchController=useRef<AbortController|undefined>(undefined),refreshController=useRef<AbortController|undefined>(undefined);
 const lastQuery=useRef(''),knownJob=useRef<string|undefined>(undefined);
 const[submittedPrompt,setSubmittedPrompt]=useState('');
 const[activeConversation,setActiveConversation]=useState<string>(),[conversationState,setConversationState]=useState<'active'|'archived'>('active'),[turns,setTurns]=useState<Turn[]>([]),[historyBefore,setHistoryBefore]=useState<number|null>(null),[historyNote,setHistoryNote]=useState(''),[historyRevision,setHistoryRevision]=useState(0),[historyLoading,setHistoryLoading]=useState(false);
 const historyCtl=useRef<AbortController|undefined>(undefined),submission=useRef<{key:string;prompt:string;conversationId?:string}|undefined>(undefined);
 useEffect(()=>()=>historyCtl.current?.abort(),[]);
 function resetConversation(){if(pollController.current||historyCtl.current||submission.current)return;setActiveConversation(undefined);setConversationState('active');setTurns([]);setHistoryBefore(null);setHistoryNote('');knownJob.current=undefined;setJob(undefined);setPrompt('');setSubmittedPrompt('');setResumable(false);setJobNotice('');}
 function selectConversation(detail:Detail){if(pollController.current||historyCtl.current||submission.current)return;setActiveConversation(detail.conversation_id);setConversationState(detail.state==='archived'?'archived':'active');setTurns(detail.turns);setHistoryBefore(detail.before);setHistoryNote((detail.legacy_history?'Partial legacy history. ':'')+(detail.retention_note??''));setPrompt('');setJobNotice('');setJob(undefined);setSubmittedPrompt('');knownJob.current=undefined;setResumable(false);const last=detail.turns[detail.turns.length-1];if(!preview&&last&&['PENDING','QUEUED','RUNNING'].includes(last.status)){knownJob.current=last.job_id;setSubmittedPrompt(last.prompt??'');setJob({job_id:last.job_id,status:last.status==='RUNNING'?'RUNNING':'PENDING'});setResumable(true);setJobNotice('Existing job is in progress. Resume waiting to check it.');}}
 function changeConversation(item:Thread){if(item.conversation_id!==activeConversation)return;if(item.state==='deleted')resetConversation();else setConversationState(item.state==='archived'?'archived':'active');}
 async function olderTurns(){if(preview||!activeConversation||!historyBefore||historyCtl.current||pollController.current)return;const ctl=new AbortController();historyCtl.current=ctl;setHistoryLoading(true);const timeout=setTimeout(()=>ctl.abort(),20000);try{const detail=readDetail(await api<Detail>(`/conversations/${encodeURIComponent(activeConversation)}?before=${historyBefore}`,token,{signal:ctl.signal}));if(!ctl.signal.aborted){setTurns(old=>Array.from(new Map([...detail.turns,...old].map(t=>[t.job_id,t])).values()));setHistoryBefore(detail.before);}else setHistoryNote('History request timed out. Try again.');}catch(e){if(historyCtl.current===ctl)setHistoryNote(e instanceof Error?e.message:'History unavailable.');}finally{clearTimeout(timeout);if(historyCtl.current===ctl){historyCtl.current=undefined;setHistoryLoading(false);}}}

 const[searchNotice,setSearchNotice]=useState(''),[jobNotice,setJobNotice]=useState(''),[resumable,setResumable]=useState(false),[started,setStarted]=useState(0),[resuming,setResuming]=useState(false);
 const[refreshes,setRefreshes]=useState<Partial<Record<View,RefreshState>>>({});
 const refreshState:RefreshState=refreshes[view]??{kind:'idle'};
 function setRefresh(next:RefreshState){setRefreshes(old=>({...old,[view]:{...next,last:next.last??old[view]?.last}}));}
 const mutationBusy=proposalBusy||confirmBusy||!!decisionBusy;
 const refreshDisabled=!token||searching||busy||mutationBusy;

 useEffect(()=>{if(demo)setToken('local-demo-customer');},[demo]);
 useEffect(()=>()=>{pollController.current?.abort();searchController.current?.abort();refreshController.current?.abort();},[]);
 // Abort read operations when leaving the workspace. Agent polling is allowed to continue across workspace navigation, but is stopped when returning to the preview landing page.
 useEffect(()=>{if(preview&&!previewEntered){pollController.current?.abort();searchController.current?.abort();}},[preview,previewEntered]);
 const visible=views.filter(x=>!['Admin Operations','Security & Governance','Observability & FinOps'].includes(x)||role==='Admin');
 async function runAgent(resume=false){
  if(!token||pollController.current||refreshController.current||historyCtl.current||(!resume&&(!prompt.trim()||conversationState==='archived')))return;
  if(!resume&&submission.current&&(submission.current.prompt!==prompt||submission.current.conversationId!==activeConversation)){setJobNotice('A submission may already exist. Restore the original prompt and select Ask Nova to recover it using the same request key.');return;}
  if(resume&&!knownJob.current)return;
  const ctl=new AbortController();pollController.current=ctl;setBusy(true);setStarted(Date.now());setResuming(resume);setJobNotice('');setResumable(false);setError('');
  let timedOut=false;const timeout=setTimeout(()=>{timedOut=true;ctl.abort();},180000);
  if(!resume){if(job&&!['PENDING','RUNNING'].includes(job.status)){const turn:Turn={job_id:job.job_id,prompt:submittedPrompt,status:job.status,text:job.result?.text};setTurns(old=>[...old.filter(t=>t.job_id!==turn.job_id),turn]);}knownJob.current=undefined;setJob(undefined);setSubmittedPrompt(prompt);}
  try{
   if(preview){await waitForDelay(8000,ctl.signal);if(!ctl.signal.aborted)setJobNotice('Animation preview complete. No AI request was sent.');return;}
   if(!resume){const request=submission.current??{key:crypto.randomUUID(),prompt,conversationId:activeConversation};submission.current=request;const result=await api<{job_id:string;conversation_id?:string;conversation_contract?:number}>('/agent/jobs',token,{method:'POST',signal:ctl.signal,headers:{'Idempotency-Key':request.key},body:JSON.stringify({prompt:request.prompt,...(request.conversationId?{conversation_id:request.conversationId}:{})})});if(typeof result.job_id!=='string'||!result.job_id)throw new Error('Job identifier unavailable. Retry the same request to recover it.');knownJob.current=result.job_id;submission.current=undefined;if(result.conversation_id)setActiveConversation(result.conversation_id);if(ctl.signal.aborted)throw new DOMException('Stopped waiting','AbortError');setJob({job_id:result.job_id,status:'PENDING'});setHistoryRevision(v=>v+1);}
   const result=await pollJob(knownJob.current!,token,ctl.signal,j=>{if(!ctl.signal.aborted)setJob(j);});
   if(ctl.signal.aborted)throw new DOMException('Stopped waiting','AbortError');
   if(!result){setResumable(true);setJobNotice('Waiting limit reached. Resume waiting to check the existing job.');}
   else if(result.status==='EXPIRED')setJobNotice('This agent job expired. You may submit a new request manually.');
   else if(result.status==='SUCCEEDED')setJobNotice('Response received.');
  }catch(err){
   if(ctl.signal.aborted){setJobNotice(preview?'Animation preview stopped.':timedOut?'Waiting timed out. The backend job may still be running.':'Stopped waiting. The backend job may still be running. If no job ID was received, check existing jobs before submitting again.');setResumable(!preview&&!!knownJob.current);}
   else{const message=err instanceof Error?err.message:'Request unavailable.';if(/\(HTTP (400|401|403|404|409|422)\)/.test(message))submission.current=undefined;setJobNotice(knownJob.current?message:submission.current?`${message} Retry the same prompt to recover the existing request key.`:message);setResumable(!!knownJob.current);}
  }finally{clearTimeout(timeout);if(pollController.current===ctl){pollController.current=undefined;setBusy(false);}}
 }
 function submit(e:React.FormEvent){e.preventDefault();void runAgent();}
 async function searchProducts(e:React.FormEvent){
  e.preventDefault();if(!token||searchController.current||refreshController.current)return;const invalid=filterError(filters);if(invalid){setSearchNotice(invalid);return;}
  const ctl=new AbortController();searchController.current=ctl;setSearching(true);setSearchNotice('');setError('');const submitted=catalogPath(query,filters);let timedOut=false;
  const timeout=setTimeout(()=>{timedOut=true;ctl.abort()},20000);
  try{if(preview){await waitForDelay(3500,ctl.signal);if(!ctl.signal.aborted)setSearchNotice('Animation preview complete. No catalog request was sent.');return;}
   lastQuery.current=submitted;
   const r=await api<CatalogResult>(submitted,token,{signal:ctl.signal});
   if(!ctl.signal.aborted)applyCatalog(r);
  }catch(err){if(!ctl.signal.aborted||timedOut){setProducts([]);setSearchNotice(timedOut?'Catalog request timed out. Search again to retry.':err instanceof Error?err.message:'Catalog unavailable.');}}
  finally{clearTimeout(timeout);if(searchController.current===ctl){searchController.current=undefined;setSearching(false);}}
 }
 async function refreshWorkspace(manual:boolean){
  if(!token||refreshController.current||(manual&&(searchController.current||pollController.current||mutationBusy)))return;
  if(['Admin Operations','Observability & FinOps','Security & Governance'].includes(view)&&role!=='Admin')return;
  if(!manual&&view==='Shopping Studio')return;
  const ctl=new AbortController();refreshController.current=ctl;setRefresh({kind:'loading'});let timedOut=false;const timeout=setTimeout(()=>{timedOut=true;ctl.abort();},20000);
  try{
   if(preview){
    if(manual)await waitForDelay(900,ctl.signal);
    if(ctl.signal.aborted)return;
    const local:LoadState={kind:'error',message:'Local design preview: backend requests are disabled.'};
    if(view==='Support Studio'){setOrdersLoad(local);setReturnsLoad(local);}if(view==='Admin Operations')setApprovalsLoad(local);if(view==='Observability & FinOps')setMetricsLoad(local);
    setRefresh({kind:'preview',message:'Local preview · no live data requested.'});return;
   }
   let ok=true;
   if(view==='Support Studio'){const results=await Promise.all([loadItems<Order>('/my/orders?limit=10',token,ctl.signal,setOrders,setOrdersLoad),loadItems<Record<string,unknown>>('/returns',token,ctl.signal,setReturns,setReturnsLoad)]);ok=results.every(Boolean);}
   else if(view==='Admin Operations')ok=await loadItems<Approval>('/admin/approvals',token,ctl.signal,setApprovals,setApprovalsLoad);
   else if(view==='Observability & FinOps')ok=await loadItems<Metric>('/admin/telemetry',token,ctl.signal,setMetrics,setMetricsLoad);
   else if(view==='Security & Governance'){const response=await api<unknown>('/admin/capabilities',token,{signal:ctl.signal});if(!response||typeof response!=='object'||Array.isArray(response))throw new Error('Capabilities response unavailable.');}
   else if(view==='Shopping Studio'){
    if(!lastQuery.current&&!knownJob.current){setRefresh({kind:'idle',message:'No previous search or agent job to refresh.'});return;}
    if(lastQuery.current){const r=await api<CatalogResult>(lastQuery.current,token,{signal:ctl.signal});if(!ctl.signal.aborted)applyCatalog(r);}
    if(knownJob.current&&!ctl.signal.aborted){const j=await api<Job>(`/agent/jobs/${encodeURIComponent(knownJob.current)}`,token,{signal:ctl.signal});if(!ctl.signal.aborted){setJob(j);const pending=j.status==='PENDING'||j.status==='RUNNING';setResumable(pending);setJobNotice(pending?'Existing job is still in progress. Resume waiting to continue.':j.status==='SUCCEEDED'?'Response received.':j.status==='EXPIRED'?'This agent job expired.':'The request could not be completed.');}}
   }
   if(!ctl.signal.aborted)setRefresh(ok?{kind:'ready',last:Date.now(),message:view==='Security & Governance'?'Capabilities retrieved · not a live security test.':undefined}:{kind:'error',message:'Some workspace data could not be refreshed.'});
  }catch(err){if(!ctl.signal.aborted)setRefresh({kind:'error',message:err instanceof Error?err.message:'Refresh unavailable.'});}
  finally{clearTimeout(timeout);if(refreshController.current===ctl){if(timedOut){const failed:LoadState={kind:'error',message:'Request timed out. Refresh to retry.'};if(view==='Support Studio'){setOrdersLoad(s=>s.kind==='loading'?failed:s);setReturnsLoad(s=>s.kind==='loading'?failed:s);}if(view==='Admin Operations')setApprovalsLoad(s=>s.kind==='loading'?failed:s);if(view==='Observability & FinOps')setMetricsLoad(s=>s.kind==='loading'?failed:s);setRefresh({kind:'error',message:'Refresh timed out.'});}refreshController.current=undefined;}}
 }

 async function createProposal(e:React.FormEvent){e.preventDefault();const order=orders.find(x=>x.name===orderName);if(!order||!lineId||proposalBusy)return;setProposalBusy(true);setError('');setSuccessMessage('');try{const result=await api<Record<string,unknown>>('/returns/proposals',token,{method:'POST',body:JSON.stringify({order_name:order.name,line_item_ids:[lineId],reason})});setProposal(result);}catch(e){setError(e instanceof Error?e.message:'Could not check return eligibility. Try again.');}finally{setProposalBusy(false);}}
 async function confirmProposal(){if(!proposal?.proposal_id||confirmBusy)return;setConfirmBusy(true);setError('');setSuccessMessage('');try{await api('/returns/confirm',token,{method:'POST',headers:{'Idempotency-Key':crypto.randomUUID()},body:JSON.stringify({proposal_id:proposal.proposal_id})});setProposal(undefined);setSuccessMessage('Return request submitted for administrator review.');setSupportRefresh(n=>n+1);}catch(e){setError(e instanceof Error?e.message:'Could not submit the return request. Refresh return status before retrying.');}finally{setConfirmBusy(false);}}

 async function decide(id:string,decision:'approve'|'reject'){if(decisionBusy)return;setDecisionBusy(id);setError('');setSuccessMessage('');try{await api(`/admin/approvals/${encodeURIComponent(id)}/decision`,token,{method:'POST',body:JSON.stringify({decision,reviewer_reason:decision==='approve'?'Approved after administrator review.':'Rejected after administrator review.'})});setSuccessMessage(decision==='approve'?'Return approved.':'Return rejected; the customer may submit a new request.');setAdminRefresh(n=>n+1);}catch(e){setError(e instanceof Error?e.message:'Could not save the administrator decision. Refresh the queue and check the current status.');}finally{setDecisionBusy(undefined);}}
 const dataRevision=view==='Support Studio'?supportRefresh:view==='Admin Operations'?adminRefresh:0;
 useEffect(()=>{
  if(!token||(preview&&!previewEntered))return;
  void refreshWorkspace(false);
  return()=>{const ctl=refreshController.current;if(ctl){refreshController.current=undefined;ctl.abort();setRefresh({kind:'idle'});}};
 },[view,token,role,dataRevision,preview,previewEntered]);
 if(preview&&!previewEntered)return <Landing preview onEnter={()=>setPreviewEntered(true)}/>;
 return <main className={'app'+(collapsed?' is-collapsed':'')+(mobileOpen?' mobile-open':'')}>
 {mobileOpen&&<button className="nm-mobile-backdrop" aria-label="Close navigation" onClick={()=>setMobileOpen(false)}/>}
 <aside className="rail" id="workspace-navigation"><div className="nm-rail-head"><Brand/><button className="nm-rail-toggle" aria-label={collapsed?'Expand sidebar':'Collapse sidebar'} aria-expanded={!collapsed} onClick={()=>setCollapsed(c=>!c)}>{collapsed?<PanelLeftOpen size={18}/>:<PanelLeftClose size={18}/>}</button></div>
 <div className="workspace"><span className="muted">WORKSPACE / USE CASE 31</span><div className="workspace-row">Commerce platform</div></div>
 <nav aria-label="Main navigation">{visible.map(v=><button key={v} aria-label={v} title={v} aria-current={view===v?'page':undefined} className={view===v?'nav active':'nav'} onClick={()=>navigate(v)}>{[<ShoppingBag/>,<MessageSquare/>,<CheckCircle2/>,<Shield/>,<Activity/>][views.indexOf(v)]}<span className="nm-nav-label">{v}</span></button>)}</nav>
 <div className="rail-bottom"><div className="secure"><LockKeyhole size={14}/>{demo?'Local preview session':'Authenticated workspace'}</div>{demo?<button className="user" aria-label="Switch demo role" onClick={()=>{if(role==='Admin'&&!['Shopping Studio','Support Studio'].includes(view))navigate('Shopping Studio');setRole(role==='Customer'?'Admin':'Customer');}}><span className="avatar"><UserRound size={16}/></span><span className="nm-user-copy">{role}<small>Demo role switch</small></span><CircleHelp size={15}/></button>:<button className="user" aria-label="Sign out" onClick={onSignOut}><LogOut size={17}/><span className="nm-user-copy">Sign out</span></button>}
 {preview&&onAuthPreview&&<button className="nm-preview-back" type="button" onClick={onAuthPreview}><LockKeyhole size={15}/><span>Preview sign-in</span></button>}{preview&&<button className="nm-preview-back" aria-label="Back to landing page" onClick={()=>{setPreviewEntered(false);setMobileOpen(false);}}><ArrowLeft size={15}/><span>Back to landing page</span></button>}<div className="nm-rail-credit">Built by Aamir</div><SocialLinks/></div></aside>
 <section className="content"><header><button className="nm-mobile-nav" aria-label={mobileOpen?'Close navigation menu':'Open navigation menu'} aria-expanded={mobileOpen} aria-controls="workspace-navigation" onClick={()=>setMobileOpen(v=>!v)}><Menu size={21}/></button><div className="crumb">Commerce <span>/</span> <b>{view}</b></div><div className="header-right"><ThemeToggle/>{demo&&<span className="demo-badge">LOCAL DEMO</span>}<span className="nm-header-role">{role==='Admin'?'Administrator':'Customer'}</span><span className="status-pill">Harness-powered workspace</span></div></header>{preview&&<div className="nm-preview-banner">Local design preview · backend requests disabled · no live data</div>}<div className="page"><div className="eyebrow"><span className="line"/> NOVAMIND AI / COMMERCE HARNESS</div><div className="nm-page-heading"><h1>{view}</h1><WorkspaceRefreshButton state={refreshState} disabled={refreshDisabled} onRefresh={()=>void refreshWorkspace(true)}/></div><p className="subtitle">{view==='Admin Operations'?'Review internal approvals and oversee controlled commerce decisions.':view==='Observability & FinOps'?'Inspect execution telemetry and reported model consumption.':view==='Security & Governance'?'Inspect application access boundaries and security verification status.':view==='Support Studio'?'Inspect order evidence and manage internal return requests.':'A secure workspace for product discovery and customer support.'}</p>
 {error&&(preview&&error==='Local design preview: backend requests are disabled.'?<p role="status" className="nm-preview-info">Local design preview · live information is not requested.</p>:<div className="error"><XCircle size={16}/>{error}</div>)}
 {view==='Shopping Studio'&&<><div className="hero"><div className="hero-copy"><div className="hero-tag"><span/>SHOPPING ASSISTANT</div><h2>Find something<br/><em>worth keeping.</em></h2><p>Ask about products, compare details, or check current stock across the store.</p></div><div className="hero-art"><div className="orb orb-a"/><div className="orb orb-b"/><div className="product-box"><Box size={35}/><span>CURATED<br/>FOR YOU</span></div><div className="spark s1">✳</div><div className="spark s2">✧</div></div><div className="hero-foot"><span>01 / 03</span><div className="bars"><i/><i/><i/></div><span>DISCOVER</span></div></div><div className="assistant-row"><div><h3><PackageSearch size={17}/> Product search</h3><p>Storefront-visible products with variant and inventory evidence</p></div><span className="available"><i/>SHOPIFY CATALOG</span></div><form className="composer" onSubmit={searchProducts}><input aria-label="Search products" disabled={searching} value={query} onChange={e=>setQuery(e.target.value)} placeholder="Search products" maxLength={100}/><CatalogFilters filters={filters} onChange={setFilters} disabled={searching||refreshState.kind==='loading'} types={productTypes}/><div className="composer-foot"><span>Draft, archived, and unpublished products are excluded.</span><button disabled={searching||refreshState.kind==='loading'}>{searching?'Searching…':'Search'} <ArrowUpRight size={15} className={searching?'nm-rotate':undefined}/></button></div></form>{searching&&<ProductSearchLoading/>}{!searching&&searchNotice&&<p role="status" className="nm-empty-search">{searchNotice}</p>}{searching?<div className="product-grid" aria-busy="true">{Array.from({length:3},(_,i)=><ProductSkeletonCard key={i}/>)}</div>:<CatalogResults products={products}/>} {preview&&!searching&&<CatalogPreview/>}<div className="assistant-row"><div><h3><MessageSquare size={17}/> Ask Nova</h3><p>Managed Harness responses appear after the asynchronous job finishes.</p></div></div><ConversationPanel token={token} preview={preview} disabled={busy||historyLoading||!!submission.current} active={activeConversation} onNew={resetConversation} onSelect={selectConversation} onChange={changeConversation} revision={historyRevision}/>{historyNote&&<p className="nm-thread-retention">{historyNote}</p>}{historyBefore!==null&&<button className="nm-refresh-btn" disabled={busy||historyLoading} onClick={()=>void olderTurns()}>Load earlier messages</button>}<ConversationTurns turns={turns} preview={preview} current={job?.job_id}/>{conversationState==='archived'&&<p role="status">This conversation is archived. Restore it from History to continue.</p>}<form className="composer" onSubmit={submit}><textarea aria-label="Message" disabled={busy||conversationState==='archived'} value={prompt} onChange={e=>setPrompt(e.target.value)} placeholder="Try “Compare these options for daily use”" maxLength={4000}/><div className="composer-foot"><span>AI responses may contain errors. Verify important details.</span><button disabled={busy||resumable||historyLoading||conversationState==='archived'||refreshState.kind==='loading'||!prompt.trim()}>{busy?'Working…':'Ask Nova'} <ArrowUpRight size={15}/></button></div></form>{busy&&<AgentWorkingPanel status={job?.status} started={started} preview={preview} resuming={resuming} onStop={()=>pollController.current?.abort()}/>}{!busy&&jobNotice&&<div className="nm-job-notice"><span role="status">{jobNotice}</span>{resumable&&<button type="button" className="nm-refresh-btn" onClick={()=>void runAgent(true)}>Resume waiting</button>}</div>}{!busy&&job?.status==='SUCCEEDED'&&typeof job.result?.text==='string'&&job.result.text&&<NovaResponse key={job.job_id} text={job.result.text} question={submittedPrompt} status={job.status}/>} {preview&&!busy&&<ResponsePreview/>}{!busy&&job?.status==='FAILED'&&<div className="error">The request could not be completed.</div>}</>}
 {view==='Support Studio'&&<SupportStudio preview={preview} orders={orders} returns={returns} ordersState={ordersLoad.kind} returnsState={returnsLoad.kind} feedback={<>{successMessage&&<p role="status" className="success">{successMessage}</p>}{error&&<p role="alert" className="error">{error}</p>}</>} orderContent={<>{ordersLoad.kind!=='ready'?<LoadMessage state={ordersLoad}/>:orders.length===0?<p>No order information is available for this account.</p>:<><label>Order<select value={orderName} onChange={e=>{setOrderName(e.target.value);setLineId('');setProposal(undefined);setSuccessMessage('');}}><option value="">Choose an order</option>{orders.map(o=><option key={o.name} value={o.name}>{o.name} · {o.fulfillment_status}</option>)}</select></label>{orders.filter(o=>o.name===orderName).map(o=><div key={o.name} className="order-card"><b>{o.name}</b><OrderEvidence order={o}/><label>Item<select value={lineId} onChange={e=>{setLineId(e.target.value);setProposal(undefined);setSuccessMessage('');}}><option value="">Choose an item</option>{o.line_items.map(i=><option key={i.id} value={i.id}>{i.title} × {i.quantity}</option>)}</select></label></div>)}</>}{ordersLoad.kind==='ready'&&orders.some(o=>o.name===orderName)&&<form className="return-form" onSubmit={createProposal}><label>Reason<textarea required minLength={3} maxLength={500} value={reason} onChange={e=>{setReason(e.target.value);setProposal(undefined);setSuccessMessage('');}} /></label><button disabled={!lineId||proposalBusy||refreshState.kind==='loading'}>{proposalBusy?'Checking eligibility…':'Check eligibility'}</button></form>}{ordersLoad.kind==='ready'&&orders.some(o=>o.name===orderName)&&proposal&&<div className="proposal"><b>{proposal.eligible?'Eligible for internal review':'Not eligible'}</b><p>{String(proposal.message??'')}</p>{proposal.eligible===true&&<button disabled={confirmBusy||refreshState.kind==='loading'} onClick={()=>void confirmProposal()}>{confirmBusy?'Submitting…':'Confirm return request'}</button>}</div>}</>} returnContent={returnsLoad.kind!=='ready'?<LoadMessage state={returnsLoad}/>:<ReturnHistory items={returns}/>}/>}
 {role==='Admin'&&view==='Admin Operations'&&<AdminOperations preview={preview} items={approvals} load={approvalsLoad} busy={decisionBusy} refreshing={refreshState.kind==='loading'} onDecision={(id,decision)=>void decide(id,decision)} notice={successMessage}/>} 
 {role==='Admin'&&view==='Security & Governance'&&<SecurityGovernance preview={preview} refresh={refreshState}/>}
 {role==='Admin'&&view==='Observability & FinOps'&&<ObservabilityBoundary><React.Suspense fallback={<p className="nm-preview-info" role="status">Loading analytics workspace…</p>}><Observability metrics={metrics} load={metricsLoad} preview={preview} theme={theme}/></React.Suspense></ObservabilityBoundary>}
 </div></section></main>;
}
const root=document.getElementById('root');if(root)createRoot(root).render(<React.StrictMode><App/></React.StrictMode>);
