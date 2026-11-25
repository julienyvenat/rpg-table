/** A player's explicit action for the AI GM (NAS recovery semantics).
 *
 * The accepted action is found again after a reload or SSO return, an ambiguous POST is retried with the
 * original operation and text, and an uncertain turn is reconciled, never replayed.
 */
import {useCallback,useEffect,useRef,useState} from 'react';
import {api,presenceRefused} from '../api';
import {op} from '../modes';
import type {Table} from './useTable';

export type AiAction={submit:(text:string)=>Promise<boolean>;disabled:boolean;retry:boolean;pending:boolean;status:string;reconcile:()=>void;busy:boolean;accepted:{text:string;n:number}|null};

export function useAiAction(table:Table):AiAction{
  const {me,context,base,lang,setError}=table;
  const [pendingAction,setPendingAction]=useState<string|null>(null),[pendingStatus,setPendingStatus]=useState(''),[restoring,setRestoring]=useState(true),[busy,setBusy]=useState(false);
  const [accepted,setAccepted]=useState<{text:string;n:number}|null>(null);
  const submitted=useRef<Record<string,unknown>|null>(null),sending=useRef(false),owner=useRef('');
  const key=table.session+':'+(me?.subject||'');
  if(owner.current!==key){owner.current=key;submitted.current=null;sending.current=false;}
  useEffect(()=>{setPendingAction(null);setPendingStatus('');setBusy(false);setRestoring(true);},[key]);
  // Recover the actor's existing queue after a page reload or SSO return.
  useEffect(()=>{if(!me||!context?.presence_ready||!context.table_ready)return;if(pendingAction){setRestoring(false);return;}let stopped=false,retry:ReturnType<typeof setTimeout>|undefined;setRestoring(true);
    const restore=async()=>{try{let offset=0;let found:any=null;do{const page=await api(base+'/actions?limit=200&offset='+offset);found=page.items.find((a:any)=>a.actor_sub===me.subject&&['queued','running','uncertain','indeterminate'].includes(a.status));if(found||offset+page.items.length>=page.total)break;offset+=page.items.length;if(!page.items.length||offset>10000)throw Error('request_failed');}while(true);
      if(!stopped){if(found){if(found.operation_id===submitted.current?.operation_id){const previous=submitted.current;submitted.current=null;setAccepted(old=>({text:String(previous?.text||''),n:(old?.n||0)+1}));}setPendingAction(found.action_id.replace('action/',''));setPendingStatus(found.status);}setRestoring(false);}}
      catch(err){if(!stopped){setError((err as Error).message);retry=setTimeout(restore,5000);}}};
    void restore();return()=>{stopped=true;if(retry)clearTimeout(retry);};
  },[me?.subject,base,context?.presence_ready,context?.table_ready,pendingAction]);
  useEffect(()=>{if(!pendingAction||!context?.presence_ready)return;let stopped=false,inFlight=false;
    const poll=async()=>{if(inFlight)return;inFlight=true;try{const result=await api(base+'/actions/'+pendingAction);if(stopped)return;setPendingStatus(result.status);
      if(['completed','failed','cancelled'].includes(result.status)){setPendingAction(null);setPendingStatus('');if(result.status!=='completed')setError(result.error_code||'request_failed');}
      else if(['uncertain','indeterminate'].includes(result.status))setError('reconciliation_required');
    }catch(err){if(!stopped){setError((err as Error).message);if(presenceRefused(err))setPendingAction(null);}}finally{inFlight=false;}};
    const timer=setInterval(poll,2000);void poll();return()=>{stopped=true;clearInterval(timer);};
  },[pendingAction,base,context?.presence_ready]);
  const submit=useCallback(async(text:string)=>{
    if(!me||!context?.character_ref||sending.current||pendingAction||restoring||(!text&&!submitted.current))return false;
    const mine=owner.current;sending.current=true;setBusy(true);setError('');
    const body=submitted.current||(submitted.current={operation_id:op(),text,character_ref:context.character_ref,lang});
    try{const result=await api(base+'/actions',{method:'POST',body:JSON.stringify(body)},me.csrf_token);if(owner.current!==mine)return false;submitted.current=null;setPendingAction(result.action_id.replace('action/',''));setPendingStatus(result.status);return true;}
    catch(err){if(owner.current===mine){setError((err as Error).message);if(presenceRefused(err))submitted.current=null;}return false;}
    finally{if(owner.current===mine){sending.current=false;setBusy(false);}}
  },[me,context?.character_ref,pendingAction,restoring,base,lang,setError]);
  const reconcile=useCallback(async()=>{if(!me||!pendingAction)return;setBusy(true);try{const result=await api(base+'/actions/'+pendingAction+'/reconcile',{method:'POST',body:'{}'},me.csrf_token);setPendingStatus(result.status);setError('');if(['completed','failed','cancelled'].includes(result.status)){setPendingAction(null);setPendingStatus('');}}catch(err){setError((err as Error).message);}finally{setBusy(false);}},[me,pendingAction,base,setError]);
  return {submit,reconcile,busy,accepted,retry:Boolean(submitted.current),pending:Boolean(pendingAction),status:pendingStatus,
    disabled:busy||table.busy||restoring||Boolean(pendingAction)||!context?.agents_ready};
}
