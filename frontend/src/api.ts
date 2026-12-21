import {noteError} from './bugReport';
/** Identifiant de la dernière requête en échec : « Signaler un problème » l'envoie pour relier les journaux (ME-9). */
let failedRequestId:string|undefined;
export const lastFailedRequestId=()=>failedRequestId;
export async function api(path:string, options:RequestInit={}, csrf?:string){
  const response=await fetch(path,{...options,credentials:'same-origin',headers:{...(options.body?{'Content-Type':'application/json'}:{}),...(csrf?{'X-CSRF-Token':csrf}:{}),...options.headers}});
  if(!response.ok){const value=await response.json().catch(()=>({}));failedRequestId=typeof value.request_id==='string'?value.request_id:response.headers.get('X-Request-ID')||failedRequestId;noteError(`${response.status} ${value.error?.code||'request_failed'} ${failedRequestId||''}`.trim());if(response.status===401&&value.error?.code!=='presence_authorization_required')window.dispatchEvent(new Event('table-session-expired'));throw Object.assign(new Error(value.error?.code||'request_failed'),{status:response.status,body:value});}
  return response.status===204?null:response.json();
}

/** Temporary failures never prove that an existing presence grant was revoked. */
export function presenceRefused(error:unknown){const status=(error as {status?:number})?.status;return typeof status==='number'&&[401,403,404,409,422].includes(status);}
