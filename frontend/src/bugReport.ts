/** Capteur de bugs du signalement (CDC Messages d'erreur guidés v1.1, ME-17) : dernières erreurs (codes et identifiants
 * de requête) et derniers événements de la partie (leur type seul, jamais leur contenu), et capture de la page telle que
 * la personne la voit : un joueur ne reçoit que ce que voit son personnage. Ni corps, ni cookie, ni stockage local. */
type Entry={at:string;text:string};
const errors:Entry[]=[];const events:Entry[]=[];
function keep(list:Entry[],max:number,text:string){list.push({at:new Date().toISOString(),text:text.slice(0,300)});if(list.length>max)list.splice(0,list.length-max);}
export const noteError=(text:string)=>keep(errors,20,text);
export const noteEvent=(text:string)=>keep(events,30,text);
if(typeof window!=='undefined'){
  window.addEventListener('error',event=>noteError(event.message||'error'));
  window.addEventListener('unhandledrejection',event=>noteError(String((event.reason as Error|undefined)?.message??event.reason)));
}
export function technicalState(){
  return {viewport:{width:window.innerWidth,height:window.innerHeight,ratio:window.devicePixelRatio||1},browser:navigator.userAgent.slice(0,300),errors:[...errors],events:[...events]};
}
const PIXELS=2_000_000,LIMIT=2_700_000;// ~300 Ko en JPEG ; le hub refuse au-delà de 2 Mo
/** Capture réduite à environ 2 millions de pixels ; rien si elle échoue (la phrase et l'état partent quand même).
 * Sans les polices de la charte : les intégrer passe par un `<base>` que la CSP (`base-uri 'none'`) refuse. */
export async function captureScreen():Promise<string|undefined>{
  try{
    const {toJpeg}=await import('html-to-image');
    const area=Math.max(1,document.body.scrollWidth*document.body.scrollHeight);
    const url=await toJpeg(document.body,{skipFonts:true,quality:.7,pixelRatio:Math.min(1,Math.sqrt(PIXELS/area)),backgroundColor:getComputedStyle(document.body).backgroundColor||'#ffffff'});
    return url.startsWith('data:image/jpeg;base64,')&&url.length<LIMIT?url:undefined;
  }catch{return undefined;}
}
