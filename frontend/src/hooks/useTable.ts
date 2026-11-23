/** Session bootstrap shared by the player, GM and TV screens: SSO identity, hub context, presence heartbeat and socket. */
import {useCallback,useEffect,useState} from 'react';
import {api} from '../api';
import {useGameWebSocket} from './useGameWebSocket';
import type {Context,Me,Party,Publication} from '../types';
import {op} from '../modes';

export const messages:Record<string,string>={unauthorized:'Reconnectez-vous pour continuer.',forbidden:'Cette action ne vous est pas autorisée.',conflict:'La table a changé. Réessayez depuis son nouvel état.',insufficient_data:'Les règles de ce personnage ne permettent pas encore ce calcul.',voice_disabled:'La voix est désactivée pour cette session.',presence_authorization_required:'Autorisez votre présence pour rejoindre la session.',connection_required:'La connexion se rétablit. Patientez un instant.',movement_exceeded:'Déplacement trop long pour ce tour.',request_failed:'Cette action est momentanément indisponible.'};

export function useTable(view:'default'|'tv'='default'){
  const session=location.pathname.split('/')[2],base=`/api/v1/sessions/${session}`;
  const [lang,setLang]=useState<'en'|'fr'>('fr');
  const [me,setMe]=useState<Me|null>(null),[context,setContext]=useState<Context|null>(null),[error,setError]=useState(''),[expired,setExpired]=useState(false),[loading,setLoading]=useState(true),[busy,setBusy]=useState(false);
  const [party,setParty]=useState<Party|null>(null),[publications,setPublications]=useState<Publication[]>([]);
  const expire=useCallback(()=>{setExpired(true);setError('unauthorized');},[]);
  useEffect(()=>{window.addEventListener('table-session-expired',expire);return()=>window.removeEventListener('table-session-expired',expire);},[expire]);
  const game=useGameWebSocket(session,Boolean(context?.presence_ready&&context.table_ready&&!expired&&(!context.tv||context.session_state==='running')),expire,lang,view);
  const refresh=useCallback(async()=>{const value=await api(base+'/browser-context');setContext(value);return value as Context;},[base]);
  useEffect(()=>{let active=true;Promise.all([api('/auth/me'),refresh()]).then(([value])=>{if(active)setMe(value);}).catch(err=>{if(active)setError(err.message);}).finally(()=>{if(active)setLoading(false);});return()=>{active=false;};},[refresh]);
  useEffect(()=>{if(!me)return;const timer=setTimeout(expire,Math.max(0,me.expires_at*1000-Date.now()-1200));return()=>clearTimeout(timer);},[me,expire]);
  useEffect(()=>{if(!context||expired)return;const timer=setInterval(()=>{if(document.visibilityState!=='visible')return;if(context.presence_ready&&me)api(base+'/heartbeat',{method:'POST',body:'{}'},me.csrf_token).then(refresh).catch(err=>{setError(err.message);setContext(old=>old?{...old,presence_ready:false}:old);});else refresh().catch(err=>setError(err.message));},30000);return()=>clearInterval(timer);},[context,base,me,expired,refresh]);
  useEffect(()=>{if(!context||context.table_ready&&(!context.tv||context.session_state==='running'))return;const timer=setInterval(()=>{refresh().catch(err=>setError(err.message));},5000);return()=>clearInterval(timer);},[context,refresh]);
  const ready=Boolean(context?.table_ready&&context.presence_ready);
  const suffix=view==='tv'?'?view=tv':'';
  const loadParty=useCallback(()=>api(base+'/party'+suffix).then(setParty).catch(()=>setParty(null)),[base,suffix]);
  const loadMedia=useCallback(()=>api(base+'/media'+suffix).then(value=>setPublications(value.items)).catch(err=>setError(err.message)),[base,suffix]);
  // Hit points live in characters: refresh on table changes and periodically, never on every chat line.
  useEffect(()=>{if(!ready)return;loadParty();loadMedia();const timer=setInterval(()=>{if(document.visibilityState==='visible')loadParty();},20000);return()=>clearInterval(timer);},[ready,loadParty,loadMedia]);
  const last=game.events.at(-1);
  useEffect(()=>{if(!last)return;if(last.type==='media.published')loadMedia();if(['state.updated','agent.effect.applied','action.completed'].includes(last.type))loadParty();},[last,loadMedia,loadParty]);
  const mutate=useCallback(async(path:string,body:Record<string,unknown>,method='POST')=>{if(!me)return null;setBusy(true);setError('');try{return await api(base+path,{method,body:JSON.stringify({operation_id:op(),...body})},me.csrf_token);}catch(err){setError((err as Error).message);return null;}finally{setBusy(false);}},[me,base]);
  return {session,base,lang,setLang,me,context,error,setError,expired,loading,busy,setBusy,game,refresh,party,loadParty,publications,mutate,ready};
}
export type Table=ReturnType<typeof useTable>;
