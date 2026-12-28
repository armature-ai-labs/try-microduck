import {html,useState} from './vendor/preact-htm.module.js';
const pause=ms=>new Promise(done=>setTimeout(done,ms));
// The board stops answering a few seconds into a power-off. Three misses in a row count as offline.
export async function waitOffline({probe,sleep=pause,tries=30}){
 let misses=0;
 for(let i=0;i<tries;i++){
  await sleep(2000);
  try{await probe();misses=0;}catch{if(++misses>=3)return true;}
 }
 return false;
}
const probe=async()=>{
 const stop=new AbortController(),timer=setTimeout(()=>stop.abort(),1500);
 try{await fetch('/api/session',{cache:'no-store',signal:stop.signal});}finally{clearTimeout(timer);}
};
export function ShutdownButton({api,onNotice}){
 const [busy,setBusy]=useState(false),[scheduled,setScheduled]=useState(false),[message,setMessage]=useState('');
 const say=(text,bad)=>{setMessage(text);onNotice?.(text,bad);};
 const shutdown=async()=>{
  if(busy||scheduled||!confirm('Safe shutdown: hold the duck first. All servos will relax and the board will power off.'))return;
  setBusy(true);say('Relaxing servos and shutting down...');
  try{
   try{const r=await api('/api/maintenance',{op:'shutdown',confirmed:true},50000);if(!r.ok)throw Error(r.error||'Shutdown not confirmed');}
   // The board can drop the connection before its reply arrives; waitOffline settles which it was.
   catch(e){if(!(e instanceof TypeError||e.name==='AbortError'))throw e;}
   setScheduled(true);say('Shutting down. Keep holding the duck...');
   if(await waitOffline({probe}))say('Studio is offline. When the board light stops, turn the battery switch off.');
   else{setScheduled(false);say('The board is still running after 60 s. Try Safe Shutdown again before cutting power.',true);}
  }catch(e){say(e.message||'Shutdown failed; check connection',true);}
  finally{setBusy(false);}
 };
 return html`<span style="display:inline-flex;flex-shrink:0"><button type="button" class="shutdown-button btn-light" disabled=${busy||scheduled} onClick=${shutdown} aria-label="Safe Shutdown: relax servos and power off">${busy?'Shutting down...':scheduled?'Shut Down':'Safe Shutdown'}</button>${message&&!onNotice?html`<span role="status" style="position:fixed;left:16px;right:16px;bottom:20px;z-index:9999;margin:auto;max-width:520px;padding:12px;border-radius:var(--radius);background:var(--panel-2);color:var(--ink);border:1px solid var(--hair-strong);white-space:normal">${message}</span>`:null}</span>`;
}
