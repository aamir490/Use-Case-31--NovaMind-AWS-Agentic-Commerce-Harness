import {invalidateRejectedToken} from './auth';
import {waitForDelay} from './wait';
export type JobStatus='PENDING'|'RUNNING'|'SUCCEEDED'|'FAILED'|'EXPIRED';
export type Job={job_id:string;status:JobStatus;result?:{text:string};error?:string};
const base=import.meta.env.VITE_API_BASE_URL??'';
export async function api<T>(path:string,token:string,init:RequestInit={}):Promise<T>{
 if(import.meta.env.VITE_LANDING_PREVIEW==='true'&&(import.meta.env.DEV||import.meta.env.MODE==='phase08c1-preview'))throw new Error('Local design preview: backend requests are disabled.');
 const response=await fetch(`${base}${path}`,{...init,headers:{Authorization:`Bearer ${token}`,'Content-Type':'application/json',...init.headers},credentials:'omit'});
 if(!response.ok){
  if(response.status===401)invalidateRejectedToken(token);
  let detail:unknown;
  try{const body:unknown=await response.json();if(body&&typeof body==='object'&&'detail' in body)detail=body.detail;}catch{/* Ignore untrusted or non-JSON error bodies. */}
  const route=path.split('?')[0];
  const label=route==='/my/orders'?'Orders':route==='/returns'?'Returns':route==='/admin/approvals'?'Approval queue':route==='/admin/telemetry'?'Telemetry':route==='/catalog/products'?'Catalog search':'Request';
  if(route==='/my/orders'&&response.status===404&&detail==='orders unavailable')throw new Error('Orders unavailable: your customer account may not be linked. Contact an administrator to verify your Shopify mapping.');
  const reason=response.status===401?'Sign in again':response.status===403?'Access denied':response.status===404?'Not found':response.status===429?'Too many requests; try again shortly':response.status===422?'Invalid request':response.status===409?'Request conflict':response.status>=500?'Temporarily unavailable':'Request failed';
  throw new Error(`${label}: ${reason} (HTTP ${response.status})`);
 }
 return response.json() as Promise<T>;
}
export async function pollJob(id:string,token:string,signal:AbortSignal,onUpdate:(job:Job)=>void){
 let delay=700;
 for(let i=0;i<40&&!signal.aborted;i++){
  const j=await api<Job>(`/agent/jobs/${encodeURIComponent(id)}`,token,{signal});
  if(signal.aborted)throw new DOMException('Stopped waiting','AbortError');
  onUpdate(j);
  if(['SUCCEEDED','FAILED','EXPIRED'].includes(j.status))return j;
  if(i<39)await waitForDelay(delay,signal);
  delay=Math.min(5000,Math.round(delay*1.5));
 }
 if(signal.aborted)throw new DOMException('Stopped waiting','AbortError');
 return undefined;
}
