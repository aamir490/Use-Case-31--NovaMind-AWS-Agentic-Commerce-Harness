import {afterEach,describe,expect,it,vi} from 'vitest';
import {cleanup,fireEvent,render,screen} from '@testing-library/react';
import {Landing} from './Landing';
import {App} from './main';
import {api} from './api';
afterEach(()=>{cleanup();vi.unstubAllEnvs();vi.unstubAllGlobals();});
describe('Phase 08C.1 landing and shell',()=>{
 it('shows branding and illustrative architecture with working controls',()=>{
  const enter=vi.fn();render(<Landing onEnter={enter}/>);
  expect(screen.getAllByText('NovaMind AI').length).toBeGreaterThan(0);
  expect(screen.getByText(/not live execution telemetry/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Pause animation'}));
  expect(screen.getByRole('button',{name:'Play animation'})).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Support & returns'}));
  expect(screen.getByText(/Internal review only/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:/Step 11:/}));
  expect(screen.getByText('Illustrative internal status available')).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Pause ambient animation'}));
  expect(screen.getByRole('button',{name:'Play ambient animation'})).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Replay animation'}));
  expect(screen.getByText('The customer asks a shopping or support question in NovaMind AI.')).toBeTruthy();
  fireEvent.click(screen.getByText('Amazon Bedrock'));expect(screen.getByText('Managed foundation-model access.')).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Launch application'}));expect(enter).toHaveBeenCalledOnce();
 });
 it('honors reduced motion and missing authentication configuration',()=>{
  vi.stubGlobal('matchMedia',vi.fn(()=>({matches:true,addEventListener:vi.fn(),removeEventListener:vi.fn()})));
  render(<Landing onEnter={vi.fn()} configured={false}/>);
  expect(screen.getByRole('button',{name:'Play animation'})).toBeTruthy();
  expect((screen.getByRole('button',{name:'Sign in'}) as HTMLButtonElement).disabled).toBe(true);
 });
 it('opens a local shell, keeps role navigation restricted, and supports sidebar collapse',()=>{
  vi.stubEnv('VITE_LANDING_PREVIEW','true');render(<App/>);
  fireEvent.click(screen.getByRole('button',{name:'Launch local workspace'}));
  expect(screen.queryByRole('button',{name:'Admin Operations'})).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'Collapse sidebar'}));
  expect(screen.getByRole('button',{name:'Expand sidebar'})).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Switch demo role'}));
  expect(screen.getByRole('button',{name:'Admin Operations'})).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Back to landing page'}));
  expect(screen.getByRole('button',{name:'Launch local workspace'})).toBeTruthy();
 });
 it('shows neutral information instead of errors for disabled preview data',async()=>{
  vi.stubEnv('VITE_LANDING_PREVIEW','true');render(<App/>);
  fireEvent.click(screen.getByRole('button',{name:'Launch local workspace'}));
  fireEvent.click(screen.getByRole('button',{name:'Support Studio'}));
  expect((await screen.findAllByText('Local design preview · live information is not requested.')).length).toBeGreaterThan(0);
 });
 it('blocks backend requests in the local design preview',async()=>{
  vi.stubEnv('VITE_LANDING_PREVIEW','true');const fetcher=vi.fn();vi.stubGlobal('fetch',fetcher);
  await expect(api('/agent/jobs','test',{method:'POST'})).rejects.toThrow('backend requests are disabled');expect(fetcher).not.toHaveBeenCalled();
 });
});

describe('Phase 08C.10B Harness-first public landing',()=>{
 it('explains the Harness, preserves commerce and qualifies the case study',()=>{
  render(<Landing onEnter={vi.fn()}/>);
  expect(screen.getByRole('heading',{name:'NovaMind AI',level:1})).toBeTruthy();
  expect(screen.getByRole('heading',{name:'What is Harness Engineering?'})).toBeTruthy();
  expect(screen.getByRole('heading',{name:'Inside the NovaMind Harness'})).toBeTruthy();
  expect(screen.getByRole('heading',{name:'What problems does the Harness solve?'})).toBeTruthy();
  expect(screen.getByRole('heading',{name:'Engineering around the model.'})).toBeTruthy();
  expect(screen.getByRole('heading',{name:'Why AWS Managed Harness?'})).toBeTruthy();
  expect(screen.getByRole('heading',{name:'Measured, not marketed.'})).toBeTruthy();
  expect(screen.getByText('78.9% fewer reported input tokens')).toBeTruthy();
  expect(screen.getByText(/not a controlled benchmark/)).toBeTruthy();
  expect(screen.getByRole('link',{name:/Explore the Harness/}).getAttribute('href')).toBe('#harness');
  expect(screen.getByRole('heading',{name:'Harness Engineering in action.'})).toBeTruthy();
 });
 it('demonstrates denial without claiming immediate loop termination',()=>{
  render(<Landing onEnter={vi.fn()}/>);
  fireEvent.click(screen.getByRole('button',{name:'Security enforcement'}));
  fireEvent.click(screen.getByRole('button',{name:/Step 6:/}));
  expect(screen.getByText(/BeforeToolCall returns deny/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Next stage'}));
  expect(screen.getByText(/loop can continue within configured limits/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:/Step 9:/}));
  expect(screen.getByText('Illustrative unauthorized action prevented')).toBeTruthy();
 });
 it('shows limits and fresh-session context, with manual replay and step selection',()=>{
  render(<Landing onEnter={vi.fn()}/>);
  fireEvent.click(screen.getByRole('button',{name:'Execution limits'}));
  fireEvent.click(screen.getByRole('button',{name:/Step 13:/}));
  expect(screen.getByText(/distinct settings, not a monetary cap/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Multi-turn context'}));
  fireEvent.click(screen.getByRole('button',{name:/Step 5:/}));
  expect(screen.getByText(/native AgentCore Memory is not claimed/)).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Replay animation'}));
  expect(screen.getByText('The customer asks a follow-up question.')).toBeTruthy();
  expect(screen.getByRole('progressbar',{name:'Illustrative execution progress'}).getAttribute('aria-valuenow')).toBe('1');
 });
 it('keeps reduced-motion manual navigation available',()=>{
  vi.stubGlobal('matchMedia',vi.fn(()=>({matches:true,addEventListener:vi.fn(),removeEventListener:vi.fn()})));
  render(<Landing onEnter={vi.fn()}/>);
  expect((screen.getByRole('button',{name:'Play animation'}) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole('button',{name:'Next stage'}));
  expect(screen.getByText(/verifies the signed-in customer and routes/)).toBeTruthy();
 });
});


describe('Phase 08C.10C-R1 educational refinement',()=>{
 it('renders the prominent definition, system roles and illustrative example',()=>{
  render(<Landing onEnter={vi.fn()}/>);
  expect(screen.getByText('The Harness is the orchestration, execution environment and controls around the reasoning model.')).toBeTruthy();
  expect(screen.getByRole('heading',{name:'Foundation Model'})).toBeTruthy();
  expect(screen.getByRole('heading',{name:'AI Agent'})).toBeTruthy();
  expect(screen.getByRole('heading',{name:'Agent Harness'})).toBeTruthy();
  expect(screen.getByRole('heading',{name:'Application Engineering'})).toBeTruthy();
  expect(screen.getByText(/Find an available black backpack under/)).toBeTruthy();
  expect(screen.getByText(/Illustrative example, not a live product search/)).toBeTruthy();
 });
});
