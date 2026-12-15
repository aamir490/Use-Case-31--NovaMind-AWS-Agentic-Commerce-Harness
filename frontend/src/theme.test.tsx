import {afterEach,describe,expect,it,vi} from 'vitest';
import {cleanup,fireEvent,render,screen} from '@testing-library/react';
import {ThemeToggle} from './Theme';
import {App} from './main';
afterEach(()=>{cleanup();localStorage.setItem('novamind-ui-theme','light');delete document.documentElement.dataset.nmTheme;vi.unstubAllEnvs();});
describe('NovaMind theme preference',()=>{
 it('defaults to dark for a visitor without a saved preference',()=>{localStorage.removeItem('novamind-ui-theme');render(<ThemeToggle/>);expect(document.documentElement.dataset.nmTheme).toBe('dark');expect(screen.getByRole('button',{name:'Switch to light mode'})).toBeTruthy();expect(localStorage.getItem('novamind-ui-theme')).toBeNull();});
 it('switches and persists the theme across remounts',()=>{localStorage.setItem('novamind-ui-theme','light');const view=render(<ThemeToggle/>);fireEvent.click(screen.getByRole('button',{name:'Switch to dark mode'}));expect(document.documentElement.dataset.nmTheme).toBe('dark');expect(localStorage.getItem('novamind-ui-theme')).toBe('dark');view.unmount();render(<ThemeToggle/>);fireEvent.click(screen.getByRole('button',{name:'Switch to light mode'}));expect(document.documentElement.dataset.nmTheme).toBe('light');});
 it('retains theme from landing to local workspace and back',()=>{localStorage.setItem('novamind-ui-theme','light');vi.stubEnv('VITE_LANDING_PREVIEW','true');render(<App/>);fireEvent.click(screen.getByRole('button',{name:'Switch to dark mode'}));fireEvent.click(screen.getByRole('button',{name:'Launch local workspace'}));expect(screen.getByRole('button',{name:'Switch to light mode'})).toBeTruthy();expect(document.documentElement.dataset.nmTheme).toBe('dark');fireEvent.click(screen.getByRole('button',{name:'Back to landing page'}));expect(screen.getByRole('button',{name:'Switch to light mode'})).toBeTruthy();});
});
