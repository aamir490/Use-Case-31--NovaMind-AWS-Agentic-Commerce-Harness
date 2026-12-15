import {useEffect,useSyncExternalStore} from 'react';
import {Moon,Sun} from 'lucide-react';
type Theme='light'|'dark';
const key='novamind-ui-theme';
const eventName='novamind-theme-change';
let fallback:Theme='dark';
function read():Theme{try{const saved=window.localStorage.getItem(key);return saved==='dark'?'dark':saved==='light'?'light':'dark';}catch{return fallback;}}
function subscribe(callback:()=>void){window.addEventListener(eventName,callback);window.addEventListener('storage',callback);return()=>{window.removeEventListener(eventName,callback);window.removeEventListener('storage',callback);};}
export function useTheme(){const theme=useSyncExternalStore(subscribe,read,()=> 'dark' as Theme);useEffect(()=>{document.documentElement.dataset.nmTheme=theme;document.querySelector('meta[name="theme-color"]')?.setAttribute('content',theme==='dark'?'#0F202B':'#C7D3D8');},[theme]);return theme;}
function setTheme(theme:Theme){fallback=theme;try{window.localStorage.setItem(key,theme);}catch{/* preference remains available for this session */}document.documentElement.dataset.nmTheme=theme;window.dispatchEvent(new Event(eventName));}
export function ThemeToggle(){const theme=useTheme();return <button type="button" className="nm-theme-toggle" aria-label={theme==='dark'?'Switch to light mode':'Switch to dark mode'} aria-pressed={theme==='dark'} title={theme==='dark'?'Switch to light mode':'Switch to dark mode'} onClick={()=>setTheme(theme==='dark'?'light':'dark')}>{theme==='dark'?<Sun size={19} aria-hidden="true"/>:<Moon size={19} aria-hidden="true"/>}<span>{theme==='dark'?'Light':'Dark'}</span></button>;}
