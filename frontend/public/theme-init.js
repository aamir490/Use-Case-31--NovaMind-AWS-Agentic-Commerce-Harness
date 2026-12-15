/* global localStorage, document */
/* Synchronous prepaint theme bootstrap; no network or credentials. */
(function(){var theme='dark';try{if(localStorage.getItem('novamind-ui-theme')==='light')theme='light';}catch{/* Storage may be unavailable; keep the existing fallback. */}document.documentElement.dataset.nmTheme=theme;var meta=document.querySelector('meta[name="theme-color"]');if(meta)meta.setAttribute('content',theme==='dark'?'#0F202B':'#C7D3D8');})();
