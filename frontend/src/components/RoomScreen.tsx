/** Écran salle, lot 1 (ES-7, ES-8) : la télé suit la table ou montre ce que le MJ impose ; le MJ la pilote d'ici. */
import {useState,type ReactNode} from 'react';
import type {Table} from '../hooks/useTable';
import type {Publication,ScreenState} from '../types';

const TEXT={
  fr:{title:'Écran salle',pick:'Choisir une image…',follow:'Suit la table',show:'Image imposée',pause:'En pause',media:'Image publiée',none:'Aucune image publiée pour l’instant.',
    kind:'Montrer comme',kinds:{image:'Image',map:'Carte',document:'Document'},caption:'Légende (facultatif)',showIt:'Montrer à l’écran',pauseIt:'Mettre en pause',
    withImage:'avec l’image choisie',back:'Revenir au suivi',zoom:'Zoom',noZoom:'Sans zoom',tap:'Touchez l’aperçu pour centrer le zoom.',private:'privée',
    privateHint:'Image privée : la montrer l’affiche sur la télé, jamais sur les téléphones des joueurs.',paused:'Pause',
    labels:{scene:'Scène',battlemap:'Carte',token:'Portrait'} as Record<string,string>},
  en:{title:'Room screen',pick:'Choose an image…',follow:'Follows the table',show:'Imposed image',pause:'Paused',media:'Published image',none:'No image published yet.',
    kind:'Show as',kinds:{image:'Image',map:'Map',document:'Document'},caption:'Caption (optional)',showIt:'Show on screen',pauseIt:'Pause',
    withImage:'with the chosen image',back:'Back to following',zoom:'Zoom',noZoom:'No zoom',tap:'Tap the preview to centre the zoom.',private:'private',
    privateHint:'Private image: showing it puts it on the TV, never on the players’ phones.',paused:'Paused',
    labels:{scene:'Scene',battlemap:'Map',token:'Portrait'} as Record<string,string>},
};
const IMAGES=['scene','battlemap','token'];
const SCALES=[1.5,2,3];
const FOLLOW:ScreenState={mode:'follow',content:null,zoom:null};
const uuid=(ref:string)=>ref.split('/')[1];

/** Ce que la télé affiche : le suivi de la table (`children`, zoomable), l'image imposée par le MJ (zoomable) ou la pause. */
export function ScreenStage({screen,file,lang,children}:{screen?:ScreenState|null;file:(ref:string)=>string;lang:'en'|'fr';children:ReactNode}){
  const state=screen||FOLLOW,text=TEXT[lang];
  const zoom=state.zoom;
  const style=zoom?{transform:`scale(${zoom.scale})`,transformOrigin:`${zoom.x*100}% ${zoom.y*100}%`}:undefined;
  if(state.mode==='pause')return <main className="tv-pause" data-screen="pause">
    {state.content?<img src={file(state.content.asset_ref)} alt={state.content.title||text.paused}/>:null}
    <p className="tv-pause-label">{text.paused}</p></main>;
  if(state.mode==='show'&&state.content)return <main className={'tv-shown kind-'+state.content.kind} data-screen="show">
    <div className="tv-zoom" style={style}><img src={file(state.content.asset_ref)} alt={state.content.title||text.kinds[state.content.kind]}/></div>
    {state.content.title&&<p className="tv-shown-title">{state.content.title}</p>}</main>;
  return <div className="tv-stage" data-screen="follow" data-zoomed={zoom?'true':undefined}><div className="tv-zoom" style={style}>{children}</div></div>;
}

/** Pilotage depuis le téléphone du MJ : image, carte ou document en plein écran, zoom, pause, retour au suivi. */
export function ScreenConsole({table}:{table:Table}){
  const snapshot=table.game.snapshot,lang=table.lang==='en'?'en':'fr',text=TEXT[lang];
  const current:ScreenState=snapshot?.screen||FOLLOW;
  const images=table.publications.filter(item=>IMAGES.includes(item.media.kind));
  const [chosen,setChosen]=useState(''),[kind,setKind]=useState<'image'|'map'|'document'>('document'),[title,setTitle]=useState('');
  const [scale,setScale]=useState(2);
  // Rien de choisi d'office : une pause sans choix reste sombre et une image privée ne part jamais sans geste du MJ.
  const picked=images.find(item=>item.media.asset_ref===chosen);
  const set=(next:Partial<ScreenState>&{mode:ScreenState['mode']})=>{
    if(!snapshot)return;
    void table.mutate('/screen',{expected_version:snapshot.version,content:null,zoom:null,...next},'PUT');
  };
  const content=picked?{kind,asset_ref:picked.media.asset_ref,title:title.trim()}:null;
  const preview=current.mode==='show'&&current.content?current.content.asset_ref:picked?.media.asset_ref;
  // Un toucher sur l'aperçu centre le zoom sur ce point de l'écran (image imposée, ou vue suivie de la table).
  const aim=(event:React.MouseEvent<HTMLElement>)=>{
    if(current.mode==='pause')return;
    const box=event.currentTarget.getBoundingClientRect();
    const x=Math.min(1,Math.max(0,(event.clientX-box.left)/box.width)),y=Math.min(1,Math.max(0,(event.clientY-box.top)/box.height));
    set({mode:current.mode,content:current.content,zoom:{x:Math.round(x*100)/100,y:Math.round(y*100)/100,scale}});
  };
  const status=current.mode==='follow'?text.follow:current.mode==='show'?text.show:text.pause;
  const name=(item:Publication)=>`${text.labels[item.media.kind]||item.media.kind} · ${uuid(item.media.asset_ref).slice(0,6)}${item.visibility==='gm'?' · '+text.private:''}`;
  return <section className="panel screen-console" aria-label={text.title}>
    <div className="section-title"><h2>{text.title}</h2><span className="screen-status" data-mode={current.mode} role="status">{status}{current.zoom?` · ${text.zoom} ×${current.zoom.scale}`:''}</span></div>
    {!images.length?<p className="muted small">{text.none}</p>:<>
      <label>{text.media}<select value={picked?.media.asset_ref||''} onChange={e=>setChosen(e.target.value)}>
        <option value="">{text.pick}</option>{images.map(item=><option key={item.event_id} value={item.media.asset_ref}>{name(item)}</option>)}</select></label>
      {picked?.visibility==='gm'&&<p className="muted small">{text.privateHint}</p>}
      <div className="fields">
        <label>{text.kind}<select value={kind} onChange={e=>setKind(e.target.value as typeof kind)}>
          {(['document','image','map'] as const).map(k=><option key={k} value={k}>{text.kinds[k]}</option>)}</select></label>
        <label>{text.caption}<input value={title} maxLength={120} onChange={e=>setTitle(e.target.value)}/></label>
      </div>
    </>}
    <div className="controls">
      <button type="button" disabled={table.busy||!snapshot||!content} onClick={()=>set({mode:'show',content})}>{text.showIt}</button>
      <button type="button" className="secondary" disabled={table.busy||!snapshot} onClick={()=>set({mode:'pause',content})}>{text.pauseIt}{content?` (${text.withImage})`:''}</button>
      <button type="button" className="secondary" disabled={table.busy||!snapshot||(current.mode==='follow'&&!current.zoom)} onClick={()=>set({mode:'follow'})}>{text.back}</button>
    </div>
    {current.mode!=='pause'&&<div className="screen-zoom">
      <div className="controls" role="group" aria-label={text.zoom}>
        {SCALES.map(s=><button key={s} type="button" className={'small'+(scale===s?'':' secondary')} aria-pressed={scale===s} onClick={()=>setScale(s)}>×{s}</button>)}
        <button type="button" className="small secondary" disabled={table.busy||!current.zoom} onClick={()=>set({mode:current.mode,content:current.content})}>{text.noZoom}</button>
      </div>
      <p className="muted small">{text.tap}</p>
      <button type="button" className="screen-preview" aria-label={text.tap} onClick={aim}>
        {current.mode==='show'&&preview?<img src={`${table.base}/media/${uuid(preview)}/file`} alt=""/>:<span>{text.follow}</span>}
        {current.zoom&&<i className="screen-aim" style={{left:`${current.zoom.x*100}%`,top:`${current.zoom.y*100}%`}}/>}
      </button>
    </div>}
  </section>;
}
