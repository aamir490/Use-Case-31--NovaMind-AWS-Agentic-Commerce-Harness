import{afterEach,describe,expect,it,vi}from'vitest';
import{cleanup,fireEvent,render,screen,waitFor}from'@testing-library/react';
import{App}from'./main';

afterEach(()=>{cleanup();vi.unstubAllGlobals();vi.unstubAllEnvs();});
function demo(){vi.stubEnv('VITE_LOCAL_DEMO','true');}
function response(data:unknown){return{ok:true,status:200,json:async()=>data};}
function switchToAdmin(){fireEvent.click(screen.getByText('Demo role switch').closest('button')!);}

describe('application access and workflows',()=>{
 it('labels password-protected development storefront links',async()=>{demo();vi.stubGlobal('fetch',vi.fn(async()=>response({catalog_contract:1,items:[{id:'gid://shopify/Product/1',title:'Synthetic board',storefront_url:'https://your-store.myshopify.com/products/synthetic-board',storefront_access:'password_protected_development',storefront_link_notice:'Password-protected development store; store password required.',description:'Synthetic',price:{amount:'729.95',currency:'INR'},variants:[]}]})));render(<App/>);await screen.findByRole('button',{name:'Shopping Studio'});fireEvent.change(screen.getByLabelText('Search products'),{target:{value:'board'}});fireEvent.click(screen.getByRole('button',{name:/^Search/}));const link=await screen.findByRole('link',{name:/Open password-protected dev store/});expect(link.getAttribute('href')).toBe('https://your-store.myshopify.com/products/synthetic-board');expect(screen.getByText(/store password required/)).toBeTruthy();});
 it('keeps administrator navigation hidden until the visibly labeled demo role changes',async()=>{demo();render(<App/>);await waitFor(()=>expect(screen.getByRole('button',{name:'Shopping Studio'})).toBeTruthy());expect(screen.queryByRole('button',{name:'Admin Operations'})).toBeNull();switchToAdmin();expect(screen.getByRole('button',{name:'Admin Operations'})).toBeTruthy();expect(screen.getByText('LOCAL DEMO')).toBeTruthy();});
 it('requires an explicit application action to confirm a return proposal',async()=>{demo();const calls:Request[]=[];vi.stubGlobal('fetch',vi.fn(async(input:RequestInfo|URL,init?:RequestInit)=>{const url=String(input);calls.push(new Request(new URL(url,location.origin),init));if(url.includes('/my/orders'))return response({items:[{name:'#SYN-1',created_at:'2026-12-01T00:00:00Z',fulfillment_status:'FULFILLED',financial_status:'PAID',total:{amount:'20.00',currency:'USD'},line_items:[{id:'gid://shopify/LineItem/1',title:'Synthetic item',quantity:1}]}]});if(url.endsWith('/returns'))return response({items:[]});if(url.endsWith('/returns/proposals'))return response({eligible:true,proposal_id:'00000000-0000-4000-8000-000000000001',message:'Internal approval proposal.'});if(url.endsWith('/returns/confirm'))return response({return_id:'return-1',status:'PENDING_APPROVAL'});return response({});}));render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Support Studio'}));await screen.findByText('Your orders and returns');await screen.findByRole('option',{name:/SYN-1/});fireEvent.change(screen.getByLabelText('Order'),{target:{value:'#SYN-1'}});fireEvent.change(screen.getByLabelText('Item'),{target:{value:'gid://shopify/LineItem/1'}});fireEvent.change(screen.getByLabelText('Reason'),{target:{value:'Synthetic demo reason'}});fireEvent.click(screen.getByRole('button',{name:'Check eligibility'}));await screen.findByText('Eligible for internal review');expect(calls.some(r=>r.url.endsWith('/returns/confirm'))).toBe(false);fireEvent.click(screen.getByRole('button',{name:'Confirm return request'}));await waitFor(()=>expect(calls.some(r=>r.url.endsWith('/returns/confirm'))).toBe(true));expect(calls.find(r=>r.url.endsWith('/returns/confirm'))?.headers.get('Idempotency-Key')).toBeTruthy();});
 it('blocks duplicate confirmation clicks while the request is pending and reports success',async()=>{demo();let finish!:(value:ReturnType<typeof response>)=>void;let confirmCalls=0;vi.stubGlobal('fetch',vi.fn(async(input:RequestInfo|URL)=>{const url=String(input);if(url.includes('/my/orders'))return response({items:[{name:'#SYN-1',created_at:'2026-12-01T00:00:00Z',fulfillment_status:'FULFILLED',financial_status:'PAID',total:{amount:'20.00',currency:'USD'},line_items:[{id:'gid://shopify/LineItem/1',title:'Synthetic item',quantity:1}]}]});if(url.endsWith('/returns'))return response({items:[]});if(url.endsWith('/returns/proposals'))return response({eligible:true,proposal_id:'proposal-1'});if(url.endsWith('/returns/confirm')){confirmCalls++;return new Promise(resolve=>{finish=resolve;});}return response({});}));render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Support Studio'}));await screen.findByText('Your orders and returns');fireEvent.change(await screen.findByLabelText('Order'),{target:{value:'#SYN-1'}});fireEvent.change(screen.getByLabelText('Item'),{target:{value:'gid://shopify/LineItem/1'}});fireEvent.change(screen.getByLabelText('Reason'),{target:{value:'Synthetic return reason'}});fireEvent.click(screen.getByRole('button',{name:'Check eligibility'}));await screen.findByText('Eligible for internal review');const confirm=screen.getByRole('button',{name:'Confirm return request'});fireEvent.click(confirm);fireEvent.click(confirm);await waitFor(()=>expect(screen.getByRole('button',{name:'Submitting…'})).toBeTruthy());expect(confirmCalls).toBe(1);finish(response({status:'PENDING_APPROVAL'}));await screen.findByRole('status',{name:''}).catch(()=>undefined);await waitFor(()=>expect(screen.getByText('Return request submitted for administrator review.')).toBeTruthy());});
 it('shows and decides only backend-provided pending approvals',async()=>{demo();const paths:string[]=[];vi.stubGlobal('fetch',vi.fn(async(input:RequestInfo|URL)=>{const url=String(input);paths.push(url);if(url.endsWith('/admin/approvals'))return response({items:[{return_id:'r-1',order_name:'#SYN-1',status:'PENDING_APPROVAL',reason:'Synthetic fixture',created_at:1}]});if(url.endsWith('/admin/telemetry'))return response({items:[]});return response({status:'APPROVED'});}));render(<App/>);switchToAdmin();fireEvent.click(screen.getByRole('button',{name:'Admin Operations'}));await screen.findByText('Synthetic fixture');fireEvent.click(screen.getByRole('button',{name:'Approve'}));await waitFor(()=>expect(paths.some(p=>p.endsWith('/admin/approvals/r-1/decision'))).toBe(true));});
});

describe('independent data and safe error states',()=>{
 function fail(status:number,detail:string){return{ok:false,status,json:async()=>({detail})};}
 it('keeps return history visible when orders are unavailable',async()=>{
  demo();
  vi.stubGlobal('fetch',vi.fn(async(input:RequestInfo|URL)=>{
   const url=String(input);
   if(url.includes('/my/orders'))return fail(404,'orders unavailable');
   if(url.endsWith('/returns'))return response({items:[{return_id:'safe-fixture',order_name:'#SYN-2',status:'PENDING_APPROVAL'}]});
   return response({});
  }));
  render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Support Studio'}));
  await screen.findByText(/customer account may not be linked/);
  await screen.findByText(/#SYN-2/);
  expect(screen.queryByText('No return requests.')).toBeNull();
 });
 it('does not fetch telemetry with approvals, or approvals with telemetry',async()=>{
  demo();const paths:string[]=[];
  vi.stubGlobal('fetch',vi.fn(async(input:RequestInfo|URL)=>{
   const url=String(input);paths.push(url);
   if(url.endsWith('/admin/approvals'))return response({items:[]});
   return fail(503,'PRIVATE_RAW_ERROR');
  }));
  render(<App/>);switchToAdmin();
  fireEvent.click(screen.getByRole('button',{name:'Admin Operations'}));
  await screen.findByText('No pending approvals.');
  expect(paths.some(p=>p.endsWith('/admin/telemetry'))).toBe(false);
  const previous=paths.filter(p=>p.endsWith('/admin/approvals')).length;
  fireEvent.click(screen.getByRole('button',{name:'Observability & FinOps'}));
  await screen.findByText(/Telemetry: Temporarily unavailable/, {}, {timeout:10000});
  expect(paths.filter(p=>p.endsWith('/admin/approvals')).length).toBe(previous);
  expect(screen.queryByText(/PRIVATE_RAW_ERROR/)).toBeNull();
  expect(screen.queryByText('No telemetry records are available yet.')).toBeNull();
 },15000);
 it('shows an approval request failure rather than an empty queue',async()=>{
  demo();vi.stubGlobal('fetch',vi.fn(async()=>fail(404,'PRIVATE_RAW_ERROR')));
  render(<App/>);switchToAdmin();
  fireEvent.click(screen.getByRole('button',{name:'Admin Operations'}));
  await screen.findByText(/Approval queue: Not found/);
  expect(screen.queryByText('No pending approvals.')).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'Shopping Studio'}));
  expect(screen.queryByText(/Approval queue: Not found/)).toBeNull();
 });
});
