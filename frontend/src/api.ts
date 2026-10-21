export async function api(path:string, options:RequestInit={}, csrf?:string){
  const response=await fetch(path,{...options,credentials:'same-origin',headers:{...(options.body?{'Content-Type':'application/json'}:{}),...(csrf?{'X-CSRF-Token':csrf}:{}),...options.headers}});
  if(!response.ok){const value=await response.json().catch(()=>({}));if(response.status===401&&value.error?.code!=='presence_authorization_required')window.dispatchEvent(new Event('table-session-expired'));throw new Error(value.error?.code||'request_failed');}
  return response.status===204?null:response.json();
}
