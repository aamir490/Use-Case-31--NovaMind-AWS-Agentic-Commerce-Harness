import {afterEach,describe,it,expect,vi} from 'vitest';
import {act,cleanup,fireEvent,render,screen,waitFor} from '@testing-library/react';
import {App} from './main';
import {waitForDelay} from './wait';
import {pollJob} from './api';
import {AgentWorkingPanel} from './Working';
const response=(data:unknown)=>({ok:true,status:200,json:async()=>data});
function deferred<T>(){let resolve!:(value:T)=>void;const promise=new Promise<T>(r=>{resolve=r});return {promise,resolve};}
function demo(){vi.stubEnv('VITE_LOCAL_DEMO','true');}
afterEach(()=>{cleanup();vi.useRealTimers();vi.unstubAllEnvs();vi.unstubAllGlobals();localStorage.setItem('novamind-ui-theme','light');delete document.documentElement.dataset.nmTheme;});
describe('workspace working states',()=>{
 it('refreshes only the last submitted catalog query, preserves input, and blocks duplicate reads',async()=>{
  demo();const next=deferred<ReturnType<typeof response>>();const fetcher=vi.fn().mockResolvedValueOnce(response({items:[],catalog_contract:1})).mockReturnValueOnce(next.promise);vi.stubGlobal('fetch',fetcher);render(<App/>);
  fireEvent.change(screen.getByLabelText('Search products'),{target:{value:'board'}});fireEvent.click(screen.getByRole('button',{name:'Search'}));await screen.findByText('No products matched this search.');
  fireEvent.change(screen.getByLabelText('Search products'),{target:{value:'new unsent query'}});const refresh=screen.getByRole('button',{name:'Refresh'});fireEvent.click(refresh);fireEvent.click(refresh);expect(fetcher).toHaveBeenCalledTimes(2);expect(String(fetcher.mock.calls[1][0])).toContain('query=board');expect(fetcher.mock.calls[1][1].method).toBeUndefined();
  expect((screen.getByLabelText('Search products') as HTMLInputElement).value).toBe('new unsent query');await act(async()=>next.resolve(response({items:[],catalog_contract:1})));await screen.findByText(/Last successful refresh:/);
 });
 it('keeps search skeletons visible while pending and clears them on error',async()=>{
  demo();const next=deferred<ReturnType<typeof response>>();const fetcher=vi.fn().mockReturnValue(next.promise);vi.stubGlobal('fetch',fetcher);render(<App/>);fireEvent.change(screen.getByLabelText('Search products'),{target:{value:'board'}});const submit=screen.getByRole('button',{name:'Search'});fireEvent.click(submit);fireEvent.click(submit);expect(fetcher).toHaveBeenCalledTimes(1);expect(screen.getByText('Searching published products…')).toBeTruthy();expect(document.querySelectorAll('.nm-skeleton')).toHaveLength(3);await act(async()=>next.resolve({ok:false,status:429,json:async()=>({})}));await screen.findByText(/Too many requests/);expect(document.querySelectorAll('.nm-skeleton')).toHaveLength(0);expect(screen.getByRole('button',{name:'Search'})).toBeEnabled();
 });
 it('refreshes support read endpoints without submitting a return',async()=>{
  demo();const fetcher=vi.fn(async()=>response({items:[]}));vi.stubGlobal('fetch',fetcher);render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Support Studio'}));await screen.findByText('No return requests.');await waitFor(()=>expect(screen.getByRole('button',{name:'Refresh'})).toBeEnabled());fireEvent.click(screen.getByRole('button',{name:'Refresh'}));await waitFor(()=>expect(fetcher).toHaveBeenCalledTimes(4));expect(fetcher.mock.calls).toHaveLength(4);for(const [path,init] of fetcher.mock.calls as unknown as [string,RequestInit][]){expect(path).toMatch(/\/my\/orders|\/returns$/);expect(init.method).toBeUndefined();}
 });
 it('offers refresh on all authorized workspaces and uses read-only admin endpoints',async()=>{
  demo();const paths:string[]=[];vi.stubGlobal('fetch',vi.fn(async(path:string,init:RequestInit)=>{paths.push(path);expect(init.method).toBeUndefined();return response(path.endsWith('/admin/capabilities')?{}:{items:[]});}));render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Switch demo role'}));for(const view of ['Admin Operations','Observability & FinOps','Security & Governance']){fireEvent.click(screen.getByRole('button',{name:view}));await waitFor(()=>expect(screen.getByRole('button',{name:'Refresh'})).toBeEnabled());fireEvent.click(screen.getByRole('button',{name:'Refresh'}));await waitFor(()=>expect(screen.getByRole('button',{name:'Refresh'})).toBeEnabled());}expect(paths.filter(p=>p.endsWith('/admin/approvals'))).toHaveLength(2);expect(paths.filter(p=>p.endsWith('/admin/telemetry'))).toHaveLength(2);expect(paths.filter(p=>p.endsWith('/admin/capabilities'))).toHaveLength(2);
 });
 it('stops and resumes existing job without repeating POST',async()=>{
  demo();let reads=0;const calls:string[]=[];vi.stubGlobal('fetch',vi.fn(async(path:string,init:RequestInit)=>{calls.push(init.method??'GET');if(path.endsWith('/agent/jobs'))return response({job_id:'fixture'});reads++;return response({job_id:'fixture',status:reads===1?'RUNNING':'SUCCEEDED',result:reads===1?undefined:{text:'Fixture response'}});}));render(<App/>);fireEvent.change(screen.getByLabelText('Message'),{target:{value:'test prompt'}});fireEvent.click(screen.getByRole('button',{name:'Ask Nova'}));await screen.findByText(/Nova is working… \(RUNNING\)/);fireEvent.click(screen.getByRole('button',{name:'Stop waiting'}));await screen.findByRole('button',{name:'Resume waiting'});fireEvent.click(screen.getByRole('button',{name:'Resume waiting'}));await screen.findByText('Fixture response');expect(calls.filter(x=>x==='POST')).toHaveLength(1);expect(screen.queryByText('Nova is working...')).toBeNull();
 });
 it('shows local animation in both themes without requests or fabricated results',async()=>{
  vi.stubEnv('VITE_LANDING_PREVIEW','true');const fetcher=vi.fn();vi.stubGlobal('fetch',fetcher);render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Launch local workspace'}));fireEvent.change(screen.getByLabelText('Message'),{target:{value:'test'}});fireEvent.click(screen.getByRole('button',{name:'Ask Nova'}));expect(screen.getByText('Nova is working...')).toBeTruthy();fireEvent.click(screen.getByRole('button',{name:'Switch to dark mode'}));expect(document.documentElement.dataset.nmTheme).toBe('dark');fireEvent.click(screen.getByRole('button',{name:'Stop waiting'}));await screen.findByText('Animation preview stopped.');expect(fetcher).not.toHaveBeenCalled();expect(screen.queryByText('AI RESPONSE')).toBeNull();
 });
 it('handles a catalog timeout and restores search controls',async()=>{
  demo();vi.useFakeTimers();vi.stubGlobal('fetch',vi.fn((_p:string,init:RequestInit)=>new Promise((_resolve,reject)=>{init.signal?.addEventListener('abort',()=>reject(new DOMException('Aborted','AbortError')),{once:true});})));render(<App/>);fireEvent.change(screen.getByLabelText('Search products'),{target:{value:'board'}});fireEvent.click(screen.getByRole('button',{name:'Search'}));await act(async()=>{await vi.advanceTimersByTimeAsync(20001)});expect(screen.getByText(/Catalog request timed out/)).toBeTruthy();expect(screen.getByRole('button',{name:'Search'})).toBeEnabled();
 });
 it('cleans elapsed timer on unmount and cancels abortable delay',async()=>{
  vi.useFakeTimers();const view=render(<AgentWorkingPanel status="RUNNING" started={Date.now()} onStop={()=>{}} preview={false} resuming={false}/>);await act(async()=>{await vi.advanceTimersByTimeAsync(2000)});expect(screen.getByLabelText('Elapsed waiting time')).toHaveTextContent('00:02');view.unmount();expect(vi.getTimerCount()).toBe(0);const ctl=new AbortController();const waiting=waitForDelay(10000,ctl.signal);const checked=expect(waiting).rejects.toMatchObject({name:'AbortError'});ctl.abort();await checked;expect(vi.getTimerCount()).toBe(0);
 });
 it('does not publish a stale polling response after abort',async()=>{
  const next=deferred<ReturnType<typeof response>>();vi.stubGlobal('fetch',vi.fn().mockReturnValue(next.promise));const ctl=new AbortController(),update=vi.fn();const task=pollJob('fixture','token',ctl.signal,update);const checked=expect(task).rejects.toMatchObject({name:'AbortError'});ctl.abort();next.resolve(response({job_id:'fixture',status:'SUCCEEDED'}));await checked;expect(update).not.toHaveBeenCalled();
 });
});
