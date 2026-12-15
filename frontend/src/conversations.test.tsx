import {afterEach,it,expect,vi} from 'vitest';
import {cleanup,fireEvent,render,screen,within,waitFor} from '@testing-library/react';
import {App} from './main';
import {ConversationPanel,ConversationTurns,readDetail,type Detail} from './Conversations';
afterEach(()=>{cleanup();vi.unstubAllGlobals();vi.unstubAllEnvs();});
it('opens a labeled synthetic history without a network request and supports archive/restore/delete',()=>{
 const fetcher=vi.fn(),select=vi.fn(),change=vi.fn(),newChat=vi.fn();vi.stubGlobal('fetch',fetcher);
 render(<ConversationPanel token="demo" preview disabled={false} onNew={newChat} onSelect={select} onChange={change} revision={0}/>);
 fireEvent.click(screen.getByRole('button',{name:'History'}));expect(screen.getByText(/Offline synthetic conversation/)).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:/Sample product discussion/}));expect(select.mock.calls[0][0].turns).toHaveLength(2);
 fireEvent.click(screen.getByRole('button',{name:'Rename'}));fireEvent.change(screen.getByLabelText('Conversation title'),{target:{value:'New title'}});fireEvent.click(screen.getByRole('button',{name:'Save title'}));expect(screen.getByRole('button',{name:/New title/})).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'Archive'}));fireEvent.click(screen.getByRole('button',{name:'Show archived'}));fireEvent.click(screen.getByRole('button',{name:'Restore'}));fireEvent.click(screen.getByRole('button',{name:'Show active'}));
 fireEvent.click(screen.getByRole('button',{name:'Delete'}));expect(change.mock.calls.at(-1)?.[0].state).toBe('active');fireEvent.click(within(screen.getByRole('group',{name:'Confirm conversation deletion'})).getByRole('button',{name:'Confirm deletion'}));expect(change.mock.calls.at(-1)?.[0].state).toBe('deleted');expect(screen.getByText('No matching conversations.')).toBeTruthy();
 fireEvent.click(screen.getByRole('button',{name:'Refresh history'}));expect(screen.getByText('No matching conversations.')).toBeTruthy();fireEvent.click(screen.getByRole('button',{name:'New chat'}));expect(newChat).toHaveBeenCalledOnce();expect(fetcher).not.toHaveBeenCalled();
});
it('renders actual stored history without duplicating the currently displayed job',()=>{render(<ConversationTurns preview={false} current="b" turns={[{job_id:'a',status:'SUCCEEDED',prompt:'First question',text:'**First answer**'},{job_id:'b',status:'SUCCEEDED',text:'Do not duplicate'},{job_id:'c',status:'UNAVAILABLE'}]}/>);expect(screen.getByText('First answer')).toBeTruthy();expect(screen.queryByText('Do not duplicate')).toBeNull();expect(screen.getByText(/Previous turn unavailable/)).toBeTruthy();});
it('rejects older conversation contracts instead of inventing missing history',()=>{expect(()=>readDetail({conversation_id:'old',latest:{text:'old'}} as unknown as Detail)).toThrow('Conversation API upgrade required.');});

it('submits a follow-up with the persisted conversation id and renders the prior turn',async()=>{
 vi.stubEnv('VITE_LOCAL_DEMO','true');const bodies:Record<string,unknown>[]=[];let job=0;
 vi.stubGlobal('fetch',vi.fn(async(path:string,init:RequestInit)=>{if(path.endsWith('/agent/jobs')){bodies.push(JSON.parse(String(init.body)));job++;return {ok:true,json:async()=>({job_id:`job-${job}`,conversation_id:'thread',conversation_contract:1})};}return {ok:true,json:async()=>({job_id:`job-${job}`,status:'SUCCEEDED',result:{text:`Reply ${job}`}})};}));
 render(<App/>);fireEvent.change(screen.getByLabelText('Message'),{target:{value:'First'}});fireEvent.click(screen.getByRole('button',{name:'Ask Nova'}));await screen.findByText('Reply 1');
 fireEvent.change(screen.getByLabelText('Message'),{target:{value:'Follow-up'}});fireEvent.click(screen.getByRole('button',{name:'Ask Nova'}));await screen.findByText('Reply 2');await waitFor(()=>expect(screen.getByText('Reply 1')).toBeTruthy());expect(bodies).toEqual([{prompt:'First'},{prompt:'Follow-up',conversation_id:'thread'}]);
});
