// Thème de l'univers de la partie (CDC « Direction artistique par univers », lot 6) : l'accent et la police des titres
// remplacent ceux de la charte ; tout le reste de la charte ne change pas. Une valeur absente ou invalide garde la charte.
export type Theme={accent?:string|null;accent_strong?:string|null;accent_soft?:string|null;on_accent?:string|null;title_font?:string|null};
const COLORS:[keyof Theme,string][]=[['accent','--da-gold'],['accent_strong','--da-gold-strong'],['accent_soft','--da-gold-soft'],['on_accent','--da-on-gold']];
const HEX=/^#[0-9a-f]{6}([0-9a-f]{2})?$/,FONT=/^[A-Za-z0-9]+( [A-Za-z0-9]+){0,5}$/;
export function applyTheme(theme:Theme|null,root:HTMLElement=document.documentElement){
  const colors=COLORS.every(([key])=>typeof theme?.[key]==='string'&&HEX.test(theme[key] as string));
  for(const [key,name] of COLORS){if(colors)root.style.setProperty(name,theme![key] as string);else root.style.removeProperty(name);}
  const font=theme?.title_font;
  if(typeof font==='string'&&FONT.test(font))root.style.setProperty('--da-font-title',`'${font}',Georgia,serif`);else root.style.removeProperty('--da-font-title');
}
