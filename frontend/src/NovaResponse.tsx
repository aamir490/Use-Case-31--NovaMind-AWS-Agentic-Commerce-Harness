import {useEffect,useRef,useState} from 'react';
import {Check,Command,Copy,ExternalLink} from 'lucide-react';
import Markdown,{defaultUrlTransform,type Components} from 'react-markdown';
import remarkGfm from 'remark-gfm';

// Model output is untrusted. No relative links, credentials, non-HTTPS schemes,
// raw HTML or images; never fetch model-generated assets.
export function safeResponseUrl(raw:string):string{
 const value=defaultUrlTransform(raw);
 // eslint-disable-next-line no-control-regex -- Reject ASCII controls in untrusted URLs.
 if(!/^https:\/\//i.test(value)||/[\u0000-\u0020\u007f\\]/.test(value))return '';
 try{const url=new URL(value);return url.protocol==='https:'&&url.hostname&&!url.username&&!url.password?url.href:'';}catch{return '';}
}
const components:Components={
 a:({href,children})=>{const safe=href?safeResponseUrl(href):'';return safe?<a href={safe} target="_blank" rel="noopener noreferrer nofollow" referrerPolicy="no-referrer">{children}<ExternalLink size={12} aria-hidden="true"/></a>:<span>{children}</span>;},
 table:({children})=><div className="nm-md-table-scroll" role="region" aria-label="Response table" tabIndex={0}><table>{children}</table></div>,
 th:({children,scope})=><th scope={scope??'col'}>{children}</th>,
 h1:({children})=><h3>{children}</h3>,h2:({children})=><h3>{children}</h3>,h3:({children})=><h4>{children}</h4>,h4:({children})=><h4>{children}</h4>,h5:({children})=><h5>{children}</h5>,h6:({children})=><h6>{children}</h6>,
 img:()=>null,
};
export function NovaResponse({text,question,status,synthetic=false}:{text:string;question?:string;status?:'SUCCEEDED';synthetic?:boolean}){
 const [copy,setCopy]=useState<'idle'|'copied'|'error'>('idle');
 const timer=useRef<ReturnType<typeof setTimeout>|undefined>(undefined),mounted=useRef(false);
 useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;clearTimeout(timer.current);};},[]);
 async function copyText(){try{await navigator.clipboard.writeText(text);if(mounted.current)setCopy('copied');}catch{if(mounted.current)setCopy('error');}if(mounted.current){clearTimeout(timer.current);timer.current=setTimeout(()=>setCopy('idle'),4000);}}
 return <section className="nm-response-shell" aria-label={synthetic?'Synthetic response preview':'NovaMind AI response'}>
 {synthetic&&<p className="nm-response-disclosure" role="status">Offline formatting fixture · synthetic data · no model invocation</p>}
 {question&&<div className="nm-response-question"><small>YOUR REQUEST</small><p>{question}</p></div>}
 <article className="nm-response-card">
 <header className="nm-response-head"><span className="nm-response-brand"><Command size={23} aria-hidden="true"/></span><div><h2>NovaMind AI</h2><p>{synthetic?'Illustrative renderer preview':'Powered by AgentCore Harness'}</p></div><button type="button" className="nm-refresh-btn nm-copy-response" onClick={()=>void copyText()} aria-label="Copy response">{copy==='copied'?<Check size={16}/>:<Copy size={16}/>}<span>{copy==='copied'?'Copied':'Copy'}</span></button></header>
 <div className="nm-copy-status" role="status">{copy==='copied'?'Response copied.':copy==='error'?'Clipboard unavailable. Select and copy the text manually.':''}</div>
 <div className="nm-markdown"><Markdown skipHtml disallowedElements={['img','script','style','iframe','object','embed','form']} remarkPlugins={[remarkGfm]} urlTransform={safeResponseUrl} components={components}>{text}</Markdown></div>
 {!synthetic&&status==='SUCCEEDED'&&<details className="nm-response-evidence"><summary>Execution details</summary><p><strong>Job status:</strong> SUCCEEDED</p><p>Tool outcomes, timing and token counts are not provided by this customer response contract.</p></details>}
 <footer className="nm-response-foot">{synthetic?'Synthetic content for formatting review only.':'AI responses may contain errors. Verify important details.'}</footer>
 </article></section>;
}
const fixture=`## Product comparison\n\nThis is **synthetic example data**, not Shopify results.\n\n| Product | Price | Availability |\n| --- | ---: | --- |\n| Sample A | ₹599.00 | Example in stock |\n| Sample B | ₹749.00 | Example in stock |\n\n### Recommendation\n\n1. Compare the listed prices.\n2. Confirm availability before ordering.\n   - Check the relevant variant.\n\n> Example note: no order was placed.\n\n---\n\n### Order formatting example\n\n- **Order:** DEMO-001\n- **Payment:** Pending (example)\n- **Fulfillment:** Fulfilled (example)\n- **Tracking:** Unavailable\n\n*Example values only.*\n\nUse \`track_order\` for an authorized order lookup.\n\n\`\`\`json\n{"example":true}\n\`\`\``;
export function ResponsePreview(){const [open,setOpen]=useState(false);return <div className="nm-response-preview"><button type="button" className="nm-refresh-btn" aria-expanded={open} onClick={()=>setOpen(v=>!v)}>{open?'Hide formatting preview':'Preview formatted response'}</button>{open&&<NovaResponse text={fixture} question="Show a sample product comparison and order summary." synthetic/>}</div>;}
