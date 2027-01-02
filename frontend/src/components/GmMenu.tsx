/** ☰ Outils du MJ (YVE-547, lot 3) : tout ce qui a quitté l'écran, rangé en six groupes comme la maquette.
 *  Une entrée ouvre l'outil existant dans un écran à part (le récit reste monté dessous) ; les liens s'ouvrent dans un autre onglet. */
import type {ReactNode} from 'react';

export const GROUPS=['Table','Préparation','Règles','Joueurs','Séance','Réglages'] as const;
export type GmGroup=typeof GROUPS[number];
export type GmTool={id:string;group:GmGroup;label:string;icon:string;sub?:ReactNode;href?:string;render?:()=>ReactNode};

type Props={name:string;tools:GmTool[];takeOver?:()=>void;onOpen:(id:string)=>void;onClose:()=>void};

export function GmMenu({name,tools,takeOver,onOpen,onClose}:Props){
  const item=(tool:GmTool)=><li key={tool.id}>{tool.href
    ?<a className="menu-link" href={tool.href} target="_blank" rel="noopener" onClick={onClose}><span aria-hidden="true" className="menu-icon">{tool.icon}</span><span className="menu-label">{tool.label}</span></a>
    :<button type="button" onClick={()=>onOpen(tool.id)}><span aria-hidden="true" className="menu-icon">{tool.icon}</span><span className="menu-label">{tool.label}</span>{tool.sub&&<small className="menu-sub">{tool.sub}</small>}</button>}</li>;
  return <div className="menu-layer"><div className="menu-scrim" onClick={onClose}/>
    <nav className="player-menu gm-menu" id="gm-menu" role="dialog" aria-label="Outils">
      <div className="menu-head"><span className="menu-hex" aria-hidden="true"/><div><strong>{name}</strong><small>Outils du MJ</small></div>
        <button type="button" className="quiet small" aria-label="Fermer le menu" onClick={onClose}>✕</button></div>
      {takeOver&&<ul className="take-over"><li><button type="button" className="gold" onClick={takeOver}><span aria-hidden="true" className="menu-icon">✋</span><span className="menu-label">Reprendre la main</span></button></li></ul>}
      {GROUPS.map(group=>{const list=tools.filter(tool=>tool.group===group);
        return list.length?<section key={group} aria-label={group}><h2 className="eyebrow">{group}</h2><ul>{list.map(item)}</ul></section>:null;})}
    </nav></div>;
}

/** Un outil ouvert depuis ☰ : écran à part, avec son retour. */
export function GmToolScreen({title,children}:{title:string;children:ReactNode}){
  return <section className="gm-tool" aria-label={title}>{children}</section>;
}
