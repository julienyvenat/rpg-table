/** Combat visual effects on the battlemap (CDC « Effets visuels de combat », lot 2 : EV-1, EV-3, EV-4, §7 ; lot 4 : EV-10).
 * Draws the cues the server already planned and filtered (`fx.played`, EV-13): JB2A animations and PixiJS
 * particles, never game state. Built as its own bundle (`/static/play/effects.js`), loaded on the first effect. */
import 'pixi.js/unsafe-eval';
import {Application,Container,Graphics,Particle,ParticleContainer,Sprite,Texture,VideoSource,detectVideoAlphaMode} from 'pixi.js';

export type Zone={shape:string|null;size_feet:number|null;width_feet:number|null;origin:{x:number;y:number}|null;direction:{x:number;y:number}|null;feet_per_cell:number|null};
export type Cue={family:string;theme:string|null;color:string|null;size:string|null;style?:string|null;start_ms:number;duration_ms:number;
  source?:string|null;target?:string|null;at?:{x:number;y:number};zone?:Zone;condition?:string;removed?:boolean;shake?:boolean;quake?:boolean;slow?:boolean;
  /** EV-11: a zone this screen sees only in part, drawn on these runs of cells `[x, y, length]` only. */
  clip?:[number,number,number][]};
/** What the battlemap lends the effects: its board, its grid, its tokens and the EV-4 feel on them. */
export type Host={board:HTMLElement;cell:number;columns:number;rows:number;feet:number;
  token:(id:string)=>{x:number;y:number;r:number}|null;shake:(id:string)=>void;quake:()=>void};
/** full: JB2A + particles (TV, PC) ; lite: particles only (phone, Safari, slow device) ; fixed: no motion. */
export type Tier='full'|'lite'|'fixed';
export type Stats={tier:Tier;target:number;fps:number|null;lowest:number|null;frames:number;played:number;skipped:number;errors:number;videos:number;downgrades:number};

const MAX_MS=2000,CLIPS='/static/fx/jb2a/',MAX_CLIPS=4;
// When too many clips would play at once, the biggest moments keep theirs; the others are particles only.
const PRIORITY=['zone_burst','projectile','ray','aura','critical','death','healing','condition','impact'];
const PHYSICAL=new Set(['slashing','piercing','bludgeoning','physical']);
const PALETTE:Record<string,number>={fire:0xff6a1a,cold:0x9fdcff,lightning:0x8fd0ff,thunder:0xc7b8ff,acid:0x9be15d,poison:0x7bc043,necrotic:0x8a5cc2,
  radiant:0xffe08a,force:0xb48cff,psychic:0xff7ad9,arcane:0xa98bff,healing:0x7ee08a,slashing:0xe6e0d6,piercing:0xe6e0d6,bludgeoning:0xd8cfc2,physical:0xd8cfc2};
const DEFAULT:Record<string,number>={miss:0xb8b8c0,critical:0xffd166,death:0x3a2a48,healing:0x7ee08a};
type Clip={file:string;w:number;h:number;ranged?:boolean;tint?:boolean};
const clip=(file:string,ranged=false,tint=false):Clip=>{const [w,h]=file.match(/(\d+)x(\d+)\.webm$/)!.slice(1).map(Number);return {file,w,h,ranged,tint};};
/** Free JB2A content only (docs/visual-effects-assets.md): one or two clips per family, by theme. */
const LIBRARY:Record<string,Record<string,Clip>>={
  projectile:{fire:clip('FireBolt_01_Regular_Orange_30ft_1600x400.webm',true),physical:clip('Piercing_Generic01_01_Regular_Orange_1000x400.webm',true),
    '*':clip('RangedMissileOnly001_01_Blue_30ft_1600x400.webm',true)},
  ray:{fire:clip('ScorchingRay_01_Regular_Orange_30ft_1600x400.webm',true),lightning:clip('ElectricArc01_01_Regular_Blue_1600x500.webm',true),
    '*':clip('EnergyBeam_01_Regular_Blue_30ft_1600x400.webm',true)},
  zone_burst:{fire:clip('Explosion_01_Orange_400x400.webm'),lightning:clip('LightningStrike01_01_Regular_Blue_800x800.webm'),
    thunder:clip('LightningStrike01_01_Regular_Blue_800x800.webm'),'*':clip('Explosion_02_Blue_400x400.webm')},
  aura:{'*':clip('OutPulse_02_Regular_BlueWhite_Burst_600x600.webm',false,true)},
  impact:{fire:clip('ImpactFire01_01_Regular_Orange_600x600.webm'),lightning:clip('StaticElectricity_01_Regular_Blue_400x400.webm'),
    physical:clip('Impact_05_Regular_Orange_400x400.webm'),'*':clip('Impact_03_Regular_Blue_400x400.webm')},
  healing:{'*':clip('HealingAbility_01_Green_400x400.webm')},
  condition:{poisoned:clip('MarkerPoison_03_Dark_Green_400x400.webm'),stunned:clip('DizzyStars_01_BlueOrange_200x200.webm'),
    dazed:clip('DizzyStars_01_BlueOrange_200x200.webm'),incapacitated:clip('DizzyStars_01_BlueOrange_200x200.webm'),
    paralyzed:clip('DizzyStars_01_BlueOrange_200x200.webm'),unconscious:clip('SleepSymbol01_01_Regular_Pink_400x400.webm')},
  critical:{'*':clip('ParticleBurstStar01_01_Regular_BluePurple_600x600.webm')},
  death:{'*':clip('MarkerSkull_03_Regular_Purple_400x400.webm')},
};

export function clipFor(cue:Cue):Clip|null{
  const family=LIBRARY[cue.family];if(!family)return null;
  if(cue.family==='condition'){if(cue.removed)return null;return family[(cue.condition||'').split('/').pop()||'']||null;}
  const theme=cue.theme&&PHYSICAL.has(cue.theme)?'physical':cue.theme||'';
  return family[theme]||family['*']||null;
}

export function deviceTier():Tier{
  if(typeof matchMedia==='function'&&matchMedia('(prefers-reduced-motion: reduce)').matches)return 'fixed';
  const agent=navigator.userAgent||'',nav=navigator as Navigator&{deviceMemory?:number};
  const apple=/iP(hone|ad|od)/.test(agent)||/Safari\//.test(agent)&&!/Chrome|Chromium|CriOS|Edg|Firefox|FxiOS/.test(agent);
  const phone=typeof matchMedia==='function'&&matchMedia('(pointer: coarse)').matches&&Math.min(screen.width,screen.height)<820;
  const slow=(nav.hardwareConcurrency||4)<=2||(nav.deviceMemory??4)<=2;
  // Safari does not play VP9 with transparency: JB2A stays on the TV and PCs (docs/visual-effects-assets.md).
  return apple||phone||slow?'lite':'full';
}
/** CDC §7 : 60 images/s on the TV and PCs, 30 on a phone. */
export function targetFps():number{return typeof matchMedia==='function'&&matchMedia('(pointer: coarse)').matches?30:60;}

type Live={update:(ms:number)=>boolean;destroy:()=>void;clip?:boolean};
/** The universe's style (EV-10, from the codex): how its particles look. Colours already come styled from the server. */
type Look={texture:Texture;smoke:boolean;twinkle:boolean;scale:number;alpha:number};
const colorOf=(cue:Cue)=>{const parsed=/^#[0-9a-f]{6}$/i.test(cue.color||'')?parseInt(cue.color!.slice(1),16):null;return parsed??PALETTE[cue.theme||'']??DEFAULT[cue.family]??0xa98bff;};
const ease=(t:number)=>1-Math.pow(1-Math.min(1,Math.max(0,t)),3);

export class Engine{
  app=new Application();layer=new Container();dot:Texture=Texture.WHITE;shard:Texture=Texture.WHITE;puff:Texture=Texture.WHITE;live:Live[]=[];timers=new Set<number>();
  prepared=new WeakMap<Cue,HTMLVideoElement>();
  stats:Stats;host:Host;feel:boolean;window:{start:number;frames:number}|null=null;slowUntil=0;low=0;
  /** « Réduire les animations » (§7, lot 5): still effects whatever the device can do, without flashes nor shaking. */
  reduced=false;
  /** PixiJS has probed how this GPU takes a video's alpha (see `video`). */
  alphaKnown=false;
  constructor(host:Host,options:{tier?:Tier;feel?:boolean;target?:number;reduced?:boolean}={}){
    this.host=host;this.feel=options.feel!==false;this.reduced=options.reduced===true;
    this.stats={tier:options.tier||deviceTier(),target:options.target||targetFps(),fps:null,lowest:null,frames:0,played:0,skipped:0,errors:0,videos:0,downgrades:0};
  }
  async init(){
    const {board,cell,columns,rows}=this.host,width=columns*cell,height=rows*cell;
    // A big map on a big screen: keep the backing store bounded (about 8 Mpx), the board is CSS-scaled anyway.
    const resolution=Math.min(this.stats.tier==='full'?Math.min(devicePixelRatio||1,1.5):1,Math.sqrt(8e6/Math.max(1,width*height)));
    await this.app.init({width,height,backgroundAlpha:0,antialias:false,resolution,autoDensity:true,autoStart:false,sharedTicker:false,preference:'webgl'});
    const canvas=this.app.canvas;
    Object.assign(canvas.style,{position:'absolute',left:'0',top:'0',width:`${width}px`,height:`${height}px`,pointerEvents:'none',zIndex:'4'});
    canvas.className='fx-layer';canvas.setAttribute('aria-hidden','true');
    board.append(canvas);
    this.app.stage.addChild(this.layer);
    const g=new Graphics();
    for(let i=8;i>=1;i--)g.circle(16,16,i*2).fill({color:0xffffff,alpha:.13});
    this.dot=this.app.renderer.generateTexture({target:g,resolution:1});g.destroy();
    // Crystalline: a sharp four-point glint. Smoky: a wide, faint puff.
    const shard=new Graphics().poly([16,0,18.5,13.5,32,16,18.5,18.5,16,32,13.5,18.5,0,16,13.5,13.5]).fill({color:0xffffff,alpha:.9}).circle(16,16,3).fill({color:0xffffff});
    this.shard=this.app.renderer.generateTexture({target:shard,resolution:1});shard.destroy();
    const puff=new Graphics();for(let i=8;i>=1;i--)puff.circle(32,32,i*4).fill({color:0xffffff,alpha:.07});
    this.puff=this.app.renderer.generateTexture({target:puff,resolution:1});puff.destroy();
    // A phone is held to 30 i/s; at 60 the screen's own rhythm is the cap (Pixi's cap would drop frames just under 16.7 ms).
    if(this.stats.target<60)this.app.ticker.maxFPS=this.stats.target;
    // The probe starts now, so that the first clip of the evening does not wait for it.
    if(this.tier==='full')void detectVideoAlphaMode().then(()=>{this.alphaKnown=true;},()=>{});
    this.app.ticker.add(ticker=>this.frame(ticker.deltaMS));
    return this;
  }
  /** The tier effects play at now: the device's, or still when animations are reduced. */
  get tier():Tier{return this.reduced?'fixed':this.stats.tier;}
  /** Plays a resolution's cues at their planned time; an effect in error is skipped, never the turn (§7). */
  play(cues:Cue[]){
    if(!Array.isArray(cues))return;
    cues=cues.slice(0,40).filter(cue=>cue&&typeof cue==='object');
    // The clips start loading now, while the earlier beats play.
    const busy=this.live.filter(effect=>effect.clip).length;
    const clips=this.tier!=='full'?[]:cues.filter(cue=>clipFor(cue)).sort((a,b)=>PRIORITY.indexOf(a.family)-PRIORITY.indexOf(b.family)).slice(0,Math.max(0,MAX_CLIPS-busy));
    for(const cue of clips){const media=document.createElement('video');media.muted=true;media.playsInline=true;media.preload='auto';media.src=CLIPS+clipFor(cue)!.file;this.prepared.set(cue,media);}
    for(const cue of cues){
      const start=Math.max(0,Math.min(MAX_MS,Number(cue.start_ms)||0));
      const timer=window.setTimeout(()=>{this.timers.delete(timer);this.start(cue);},start);
      this.timers.add(timer);
    }
  }
  start(cue:Cue){
    try{
      const made=this.effect(cue);
      // A clip loaded for nothing (cue skipped, lighter tier meanwhile) stops downloading.
      const media=this.prepared.get(cue);
      if(media&&!made?.clip){media.removeAttribute('src');media.load();}
      this.prepared.delete(cue);
      if(!made){this.stats.skipped++;return;}
      this.live.push(made);this.stats.played++;
      if(!this.app.ticker.started){this.window=null;this.app.ticker.start();}
    }catch{this.stats.errors++;}
  }
  frame(ms:number){
    const now=performance.now();
    if(this.slowUntil&&now>this.slowUntil){this.app.ticker.speed=1;this.slowUntil=0;}
    this.live=this.live.filter(effect=>{let going=false;try{going=effect.update(ms);}catch{this.stats.errors++;}if(!going)try{effect.destroy();}catch{}return going;});
    this.measure(now);
    if(!this.live.length&&!this.timers.size){this.app.render();this.app.ticker.stop();this.window=null;}
  }
  /** Frames per second while effects play; a device that cannot keep up gets lighter effects (§7). Two slow seconds
   * in a row, so that one hiccup (a video decoder starting) does not lighten a TV for the whole evening. */
  measure(now:number){
    this.stats.frames++;
    if(!this.window){this.window={start:now,frames:0};return;}
    this.window.frames++;
    const span=now-this.window.start;
    if(span<1000)return;
    const fps=Math.round(this.window.frames*1000/span);
    this.stats.fps=fps;this.stats.lowest=this.stats.lowest===null?fps:Math.min(this.stats.lowest,fps);
    this.window={start:now,frames:0};
    this.low=fps<this.stats.target*.8?this.low+1:0;
    if(this.low>=2&&this.stats.tier!=='fixed'){this.stats.tier=this.stats.tier==='full'?'lite':'fixed';this.stats.downgrades++;this.low=0;}
  }
  point(id:string|null|undefined){return id?this.host.token(id):null;}
  cells(p:{x:number;y:number}){return {x:p.x*this.host.cell,y:p.y*this.host.cell};}
  effect(cue:Cue):Live|null{
    const {cell}=this.host,color=colorOf(cue),length=Math.min(MAX_MS,Math.max(200,Number(cue.duration_ms)||700));
    const target=this.point(cue.target),source=this.point(cue.source);
    const feel=this.feel&&this.tier!=='fixed';
    if(feel&&cue.shake&&cue.target&&target)this.host.shake(cue.target);
    if(feel&&cue.quake)this.host.quake();
    if(feel&&cue.slow){this.app.ticker.speed=.35;this.slowUntil=performance.now()+380;}
    let from:{x:number;y:number}|null=null,to:{x:number;y:number}|null=null,radius=cell;
    if(cue.family==='projectile'||cue.family==='ray'){
      from=source;to=target||(cue.at?this.cells(cue.at):null);
      if(cue.zone?.origin){const z=this.zoneGeometry(cue.zone);from=from||z.from;to=z.to;}
      if(!from||!to)return null;
    }else if(cue.zone?.origin){const z=this.zoneGeometry(cue.zone);to=z.center;radius=z.radius;}
    else if(target){to=target;radius=target.r;}
    else return null;
    const parent=this.clipped(cue);
    if(!parent)return null;
    const own=(live:Live):Live=>parent===this.layer?live:{...live,destroy:()=>{live.destroy();parent.destroy({children:true});}};
    if(this.tier==='fixed')return own(this.still(parent,to,radius,color,cue.family));
    const parts=this.particles(parent,cue,from,to!,radius,color,length);
    const art=this.tier==='full'&&this.prepared.has(cue)?this.video(parent,cue,from,to!,radius,length):null;
    let age=0,wall=performance.now();
    return own({clip:Boolean(art),update:(ms:number)=>{age+=ms;parts.update(age/length);art?.update(age/length);return age<length&&performance.now()-wall<MAX_MS;},
      destroy:()=>{parts.destroy();art?.destroy();}});
  }
  /** EV-11: the server sends `clip` when this screen sees a zone only in part; nothing is drawn off those cells.
   * A clip that cannot be read hides the effect rather than show it whole. */
  clipped(cue:Cue):Container|null{
    if(cue.clip===undefined)return this.layer;
    const runs=Array.isArray(cue.clip)?cue.clip.filter(run=>Array.isArray(run)&&run.length===3&&run.every(n=>Number.isFinite(n))):[];
    if(!runs.length||runs.length!==cue.clip.length)return null;
    const {cell}=this.host,mask=new Graphics(),group=new Container();
    for(const [x,y,w] of runs)mask.rect(x*cell,y*cell,w*cell,cell);
    mask.fill(0xffffff);
    group.addChild(mask);group.mask=mask;this.layer.addChild(group);
    return group;
  }
  zoneGeometry(zone:Zone){
    const {cell}=this.host,feet=zone.feet_per_cell||this.host.feet||5,size=(zone.size_feet||0)/feet,o=zone.origin!;
    const d=zone.direction||{x:1,y:0},n=Math.hypot(d.x,d.y)||1,ux=d.x/n,uy=d.y/n;
    const center=zone.shape==='cone'||zone.shape==='cube'||zone.shape==='line'?{x:o.x+ux*size/2,y:o.y+uy*size/2}:o;
    return {center:{x:center.x*cell,y:center.y*cell},radius:Math.max(cell/2,(zone.shape==='sphere'||zone.shape==='cylinder'||zone.shape==='emanation'?size:size/2)*cell),
      from:{x:o.x*cell,y:o.y*cell},to:{x:(o.x+ux*size)*cell,y:(o.y+uy*size)*cell}};
  }
  /** Reduced motion or a device too slow: a still glow that only fades. */
  still(parent:Container,at:{x:number;y:number},radius:number,color:number,family:string):Live{
    const g=new Graphics().circle(at.x,at.y,Math.max(8,radius*.9)).stroke({width:family==='miss'?2:4,color,alpha:.9});
    parent.addChild(g);let age=0;
    return {update:ms=>{age+=ms;g.alpha=1-age/700;return age<700;},destroy:()=>g.destroy()};
  }
  look(cue:Cue):Look{
    if(cue.style==='crystalline')return {texture:this.shard,smoke:false,twinkle:true,scale:.8,alpha:1};
    if(cue.style==='smoky')return {texture:this.puff,smoke:true,twinkle:false,scale:.9,alpha:.75};
    return {texture:this.dot,smoke:false,twinkle:false,scale:1,alpha:1};
  }
  particles(parent:Container,cue:Cue,from:{x:number;y:number}|null,to:{x:number;y:number},radius:number,color:number,length:number){
    const lite=this.tier==='lite',{cell}=this.host,look=this.look(cue);
    const count=Math.round(({zone_burst:90,aura:60,ray:60,projectile:40,impact:30,healing:36,condition:24,critical:60,miss:18,death:40} as Record<string,number>)[cue.family]??30)*(lite?.5:1);
    const box=new ParticleContainer<Particle>({texture:look.texture,dynamicProperties:{position:true,vertex:true,color:true}});
    box.label=`fx:${cue.family}:${look.texture===this.dot?'default':cue.style}`;
    // Smoke darkens what it covers: it is not added to the light.
    box.blendMode=cue.family==='death'||cue.family==='miss'||look.smoke?'normal':'add';
    const items:{p:Particle;x:number;y:number;vx:number;vy:number;life:number;delay:number;size:number;phase:number}[]=[];
    const rnd=(a:number,b:number)=>a+Math.random()*(b-a);
    for(let i=0;i<count;i++){
      const angle=rnd(0,Math.PI*2),speed=rnd(.2,1);let x=to.x,y=to.y,vx=Math.cos(angle)*speed,vy=Math.sin(angle)*speed,delay=0,size=rnd(.25,.7);
      const tint=cue.family==='death'?0x2a2030:cue.family==='critical'&&i%2?0xffffff:color;
      if(cue.family==='projectile'||cue.family==='ray'){const t=i/count;x=from!.x+(to.x-from!.x)*t;y=from!.y+(to.y-from!.y)*t;vx*=.15;vy*=.15;delay=cue.family==='projectile'?t*.7:rnd(0,.3);}
      else if(cue.family==='aura'){x=to.x+Math.cos(angle)*radius*.4;y=to.y+Math.sin(angle)*radius*.4;vx*=.6;vy*=.6;}
      else if(cue.family==='healing'||cue.family==='death'){x=to.x+rnd(-radius,radius)*.7;y=to.y+rnd(-radius,radius)*.5;vx=rnd(-.1,.1);vy=-rnd(.3,.8);}
      else if(cue.family==='condition'){x=to.x+Math.cos(angle)*radius;y=to.y+Math.sin(angle)*radius*.5;vx=-Math.sin(angle)*.5;vy=Math.cos(angle)*.25;size*=.7;}
      else if(cue.family==='miss'){x=to.x+radius*.9;y=to.y+rnd(-radius,radius)*.5;vx=rnd(.3,.9);vy=rnd(-.2,.2);size*=1.4;}
      size*=look.scale;
      const p=new Particle({texture:look.texture,x,y,anchorX:.5,anchorY:.5,scaleX:size,scaleY:size,tint,alpha:0});
      items.push({p,x,y,vx,vy,life:rnd(.55,1),delay,size,phase:rnd(0,Math.PI*2)});box.addParticle(p);
    }
    parent.addChild(box);
    const reach=Math.max(cell,radius)*(cue.family==='zone_burst'?1:cue.family==='critical'?1.4:.8);
    return {update:(t:number)=>{
      for(const it of items){
        const local=(t-it.delay)/Math.max(.05,it.life-it.delay*.5);
        if(local<0){it.p.alpha=0;continue;}
        const k=ease(local);
        // Smoke drifts up and spreads; glints flicker.
        it.p.x=it.x+it.vx*reach*k;it.p.y=it.y+it.vy*reach*k-(look.smoke?reach*.35*k:0);
        it.p.alpha=Math.max(0,local<.15?local/.15:1-(local-.15)/.85)*(cue.removed?.5:1)*look.alpha*(look.twinkle?.55+.45*Math.abs(Math.sin(it.phase+local*14)):1);
        const s=it.size*(cue.family==='zone_burst'||cue.family==='critical'?1+k:1)*(look.smoke?1+.8*k:1);it.p.scaleX=s;it.p.scaleY=s;
      }
    },destroy:()=>box.destroy()};
  }
  /** A JB2A clip as a video texture; if it cannot start quickly it is dropped and the particles stay (§7). */
  video(parent:Container,cue:Cue,from:{x:number;y:number}|null,to:{x:number;y:number},radius:number,length:number){
    const chosen=clipFor(cue);if(!chosen)return null;
    const media=this.prepared.get(cue)!;
    let sprite:Sprite|null=null,texture:Texture|null=null,gone=false;
    const ready=()=>{
      if(gone||sprite)return;
      // A VideoSource reads its video after Pixi's alpha probe (8.23): destroyed meanwhile (clip over, slow probe
      // without a GPU), it throws on a null video. The clip starts only once the probe is known.
      if(!this.alphaKnown){void detectVideoAlphaMode().then(()=>{this.alphaKnown=true;ready();},()=>{});return;}
      try{
        texture=new Texture({source:new VideoSource({resource:media,autoPlay:true,loop:false,muted:true,playsinline:true})});
        sprite=new Sprite(texture);
        if(chosen.tint)sprite.tint=colorOf(cue);
        const {cell}=this.host;
        if(chosen.ranged&&from){
          // JB2A ranged clips keep 200 px of margin at each end.
          const dx=to.x-from.x,dy=to.y-from.y,dist=Math.hypot(dx,dy),span=chosen.w-400;
          sprite.anchor.set(200/chosen.w,.5);sprite.position.set(from.x,from.y);sprite.rotation=Math.atan2(dy,dx);
          sprite.scale.set(dist/span,Math.min(dist/span,cell*2/chosen.h));
        }else{
          const scale:Record<string,number>={zone_burst:1.15,aura:1.15,critical:1.5,impact:1.4,healing:1.3,condition:1.2,death:1.3};
          const size=radius*2*(scale[cue.family]||1);
          sprite.anchor.set(.5);sprite.position.set(to.x,to.y);sprite.width=size;sprite.height=size*chosen.h/chosen.w;
        }
        parent.addChildAt(sprite,0);this.stats.videos++;
        if(this.app.ticker.speed<1)media.playbackRate=.5;
      }catch{this.stats.errors++;}
    };
    media.addEventListener('error',()=>{gone=true;},{once:true});
    if(media.readyState>=3)ready();else media.addEventListener('canplay',ready,{once:true});
    const late=window.setTimeout(()=>{if(!sprite)gone=true;},350);
    return {update:(t:number)=>{if(sprite)sprite.alpha=t>.8?Math.max(0,(1-t)/.2):1;},
      // autoUpdate off first: a VideoSource destroyed while playing stays on Pixi's shared ticker (8.23), and every
      // clip played would slow every later frame.
      destroy:()=>{gone=true;clearTimeout(late);if(texture)(texture.source as VideoSource).autoUpdate=false;sprite?.destroy();texture?.destroy(true);media.pause();media.removeAttribute('src');media.load();}};
  }
  destroy(){for(const t of this.timers)clearTimeout(t);this.timers.clear();for(const e of this.live)try{e.destroy();}catch{}this.live=[];this.app.destroy(true);}
}

export async function createEngine(host:Host,options?:{tier?:Tier;feel?:boolean;target?:number;reduced?:boolean}){return new Engine(host,options).init();}

// Lot 7 of the walls (clouds, grey explored areas, shadows): same bundle, one PixiJS.
export {createFog} from './fog';
