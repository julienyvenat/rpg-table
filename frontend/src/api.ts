export async function api(path:string, options:RequestInit={}, csrf?:string){
  const response=await fetch(path,{...options,credentials:'same-origin',headers:{...(options.body?{'Content-Type':'application/json'}:{}),...(csrf?{'X-CSRF-Token':csrf}:{}),...options.headers}});
  if(!response.ok){if(response.status===401)window.dispatchEvent(new Event('table-session-expired'));const value=await response.json().catch(()=>({}));throw new Error(value.error?.code||'request_failed');}
  return response.status===204?null:response.json();
}
