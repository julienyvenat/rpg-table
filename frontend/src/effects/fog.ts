/** Clouds, grey explored areas, shadows and light on the battlemap and the exploration map (CDC « Murs, portes, vision
 * et éclairage », lot 7 : MV-11, MV-13, MV-28 ; CDC Direction artistique, lot 4 : EX-DA-3, EX-DA-3b, EX-DA-5, CB-DA-1).
 * Drawing only: the server already computed what this screen may see. One character per cell, `cells` (0 unexplored,
 * 1 explored out of sight, 2 visible: `vision.cells` on a map with walls, the lot 1 fog otherwise) and `light`
 * (0 darkness, 1 dim, 2 bright); nothing hidden reaches the browser, so nothing here can reveal it. Players and the TV
 * get opaque volumetric clouds; the GM, who sees everything, gets them semi-transparent and may switch them off. A ring
 * of fine hexagons borders the discovered area; on a map with walls a light line follows what the characters see.
 * Part of the effects bundle (one PixiJS for both). */
import {Application,Container,Graphics,Sprite,Texture,TilingSprite} from 'pixi.js';
import {targetFps} from './engine';
import type {Tier} from './engine';

export type FogHost={board:HTMLElement;cell:number;columns:number;rows:number};
/** `sight`: the cells come from the walls' vision, so their visible area gets its line (CB-DA-1). `region`: the
 * border hexagons follow the region's hexagonal grid (DA lot 2) instead of a finer ring. */
export type FogView={cells:string;light?:string|null;sight?:boolean;region?:boolean};
export type FogOptions={gm:boolean;clouds:boolean};
export type FogStats={tier:Tier;target:number;fps:number|null;frames:number;draws:number;downgrades:number};

// The clouds: a blue-grey night under lit billows and finer wisps, light from the top left (charte: night #0b0c16).
const CLOUD=[26,29,44],NIGHT=[11,12,22],WISP=[196,202,224];
// Opacity of a cell's cover by state (0, 1, 2) and of its shadow by light (0, 1, 2), for players and for the GM.
const COVER={player:[1,.55,0],gm:[.45,.22,0]};
const SHADE={player:[.6,.3,0],gm:[.42,.18,0]};
// Line opacity; the border hexagons are fainter on a square grid, where they are not the map's own cells.
const LINES={hex:{player:.4,gm:.3},square:{player:.28,gm:.2},sight:{player:.75,gm:.55}};
const TEXT=0xecebf1;
const DRIFT=.012; // cells per millisecond: a slow wind
const DISSIPATE=1400; // ms for the clouds over newly discovered cells to thin out

const media=(query:string)=>typeof matchMedia==='function'&&matchMedia(query).matches;
/** EX-DA-5: still clouds on a phone (and with reduced motion, or on a slow device); drifting on a TV, PC or tablet. */
export function fogTier():Tier{
  if(media('(prefers-reduced-motion: reduce)'))return 'fixed';
  const nav=navigator as Navigator&{deviceMemory?:number};
  const phone=media('(pointer: coarse)')&&Math.min(screen.width,screen.height)<600;
  const slow=(nav.hardwareConcurrency||4)<=2||(nav.deviceMemory??4)<=2;
  return phone||slow?'fixed':'full';
}

/** A seamless value noise (0-1), `octaves`: [cells across the tile, weight]. */
function field(size:number,octaves:[number,number][]){
  const grids=octaves.map(([n,w])=>{const v=new Float32Array(n*n);for(let i=0;i<v.length;i++)v[i]=Math.random();return {n,w,v};});
  const smooth=(t:number)=>t*t*(3-2*t),out=new Float32Array(size*size);
  for(let y=0;y<size;y++)for(let x=0;x<size;x++){
    let value=0;
    for(const {n,w,v} of grids){
      const fx=x/size*n,fy=y/size*n,x0=Math.floor(fx),y0=Math.floor(fy),tx=smooth(fx-x0),ty=smooth(fy-y0);
      const at=(i:number,j:number)=>v[((j%n)*n)+(i%n)];
      const top=at(x0,y0)*(1-tx)+at(x0+1,y0)*tx,bottom=at(x0,y0+1)*(1-tx)+at(x0+1,y0+1)*tx;
      value+=(top*(1-ty)+bottom*ty)*w;
    }
    out[y*size+x]=value;
  }
  return out;
}

/** A tileable cloud texture, drawn once: density from the noise, lit where it rises towards the top left (volume). */
function clouds(size:number,octaves:[number,number][],threshold:number,gain:number,alpha:number){
  const canvas=document.createElement('canvas');canvas.width=canvas.height=size;
  const g=canvas.getContext('2d')!,image=g.createImageData(size,size),v=field(size,octaves),step=Math.max(2,size>>6);
  for(let y=0;y<size;y++)for(let x=0;x<size;x++){
    const value=v[y*size+x],density=Math.max(0,Math.min(1,(value-threshold)*gain));
    const lit=Math.max(.45,Math.min(1,.74+(value-v[((y+step)%size)*size+(x+step)%size])*2.4)),k=(y*size+x)*4;
    image.data[k]=WISP[0]*lit;image.data[k+1]=WISP[1]*lit;image.data[k+2]=WISP[2]*lit;image.data[k+3]=Math.round(density*alpha);
  }
  g.putImageData(image,0,0);
  return canvas;
}

/** One pixel per cell; drawn stretched with linear filtering, so that edges fade over a cell like soft shadows. */
function cellCanvas(columns:number,rows:number){const c=document.createElement('canvas');c.width=columns;c.height=rows;return c;}
function cellTexture(canvas:HTMLCanvasElement){const texture=Texture.from(canvas);texture.source.scaleMode='linear';return texture;}
function paint(canvas:HTMLCanvasElement,count:number,pixel:(i:number)=>[number,number,number,number]){
  const g=canvas.getContext('2d')!,image=g.createImageData(canvas.width,canvas.height);
  for(let i=0;i<count;i++){const [r,gr,b,a]=pixel(i),k=i*4;image.data[k]=r;image.data[k+1]=gr;image.data[k+2]=b;image.data[k+3]=a;}
  g.putImageData(image,0,0);
}

export class Fog{
  app=new Application();host:FogHost;view:FogView={cells:''};options:FogOptions;stats:FogStats;
  layer=new Container();cover!:Sprite;cloud=new Container();billows!:TilingSprite;wisps!:TilingSprite;mask!:Sprite;shade!:Sprite;
  hexes=new Graphics();sight=new Graphics();
  canvases:{cover:HTMLCanvasElement;mask:HTMLCanvasElement;shade:HTMLCanvasElement};window:{start:number;frames:number}|null=null;low=0;
  /** Cover and unexplored amount per cell: what is drawn, and what the server's state asks for (the clouds thin out
   * towards it, EX-DA-3). */
  now:{cover:Float32Array;mask:Float32Array};goal:{cover:Float32Array;mask:Float32Array};from:{cover:Float32Array;mask:Float32Array};
  fading=false;fadeStart=0;drawn=false;
  constructor(host:FogHost,options:FogOptions,settings:{tier?:Tier;target?:number}={}){
    this.host=host;this.options=options;
    this.stats={tier:settings.tier||fogTier(),target:settings.target||targetFps(),fps:null,frames:0,draws:0,downgrades:0};
    const {columns,rows}=host,count=columns*rows;
    this.canvases={cover:cellCanvas(columns,rows),mask:cellCanvas(columns,rows),shade:cellCanvas(columns,rows)};
    this.now={cover:new Float32Array(count),mask:new Float32Array(count)};
    this.goal={cover:new Float32Array(count),mask:new Float32Array(count)};
    this.from={cover:new Float32Array(count),mask:new Float32Array(count)};
  }
  async init(){
    const {board,cell,columns,rows}=this.host,width=columns*cell,height=rows*cell;
    // Soft content: no need for the device's full density; a phone draws at half resolution (§7, 30 i/s).
    const resolution=Math.min(this.stats.tier==='full'?1:.5,Math.sqrt(4e6/Math.max(1,width*height)));
    await this.app.init({width,height,backgroundAlpha:0,antialias:false,resolution,autoStart:false,sharedTicker:false,preference:'webgl'});
    // Still clouds must cost nothing on a phone: Pixi's system ticker asks for a frame 60 times a second while its
    // pointer events (nothing to click here) or its scheduler (texture collection: this layer keeps its few textures
    // until it is destroyed) listen to it.
    this.app.renderer.events?.setTargetElement(null as unknown as HTMLElement);
    this.app.renderer.scheduler.destroy();
    const canvas=this.app.canvas;
    Object.assign(canvas.style,{position:'absolute',left:'0',top:'0',width:`${width}px`,height:`${height}px`,pointerEvents:'none'});
    canvas.className='vision-layer';canvas.setAttribute('aria-hidden','true');
    canvas.dataset.tier=this.stats.tier;canvas.dataset.fading='0';
    // Over the map image, the grid and the zone templates (as the lot 1 masks were), under the tokens (the party
    // always knows where its characters stand).
    const under=board.querySelector('.zone-layer')||board.querySelector('.grid');
    if(under)under.after(canvas);else board.prepend(canvas);
    this.cover=new Sprite(cellTexture(this.canvases.cover));
    this.shade=new Sprite(cellTexture(this.canvases.shade));
    this.mask=new Sprite(cellTexture(this.canvases.mask));
    for(const sprite of [this.cover,this.shade,this.mask]){sprite.width=width;sprite.height=height;}
    // Two layers drifting at their own pace give the clouds depth: big lit billows, finer wisps above them.
    this.billows=new TilingSprite({texture:Texture.from(clouds(256,[[3,.55],[6,.28],[12,.17]],.36,2,215)),width,height});
    this.billows.tileScale.set(cell*10/256);
    this.wisps=new TilingSprite({texture:Texture.from(clouds(128,[[4,.5],[8,.3],[16,.2]],.46,2.4,130)),width,height});
    this.wisps.tileScale.set(cell*5/128);
    this.cloud.addChild(this.billows,this.wisps);
    this.cloud.mask=this.mask;
    this.layer.addChild(this.shade,this.cover,this.cloud,this.mask,this.hexes,this.sight);
    this.app.stage.addChild(this.layer);
    if(this.stats.target<60)this.app.ticker.maxFPS=this.stats.target;
    this.app.ticker.add(ticker=>this.frame(ticker.deltaMS));
    return this;
  }
  /** A new state from the server, or the GM switching the clouds: new goals, lines and shadows, then one frame (or
   * the clouds thinning out over the newly discovered cells). */
  update(view:FogView,options:FogOptions=this.options){
    const changed=this.drawn&&view.cells!==this.view.cells;
    this.view=view;this.options=options;
    const {columns,rows}=this.host,count=columns*rows,who=options.gm?'gm':'player';
    const cells=view.cells.length===count?view.cells:'0'.repeat(count);
    const light=view.light&&view.light.length===count?view.light:null;
    const shown=!options.gm||options.clouds;
    for(let i=0;i<count;i++){
      const state=+cells[i]||0;
      this.goal.cover[i]=shown?COVER[who][state]:0;
      this.goal.mask[i]=shown&&state===0?1:0;
    }
    // Shadows: what the light leaves dark. Players only learn the light of what they see; the GM, of the whole map.
    paint(this.canvases.shade,count,i=>{
      // The GM's switch takes the whole layer away: the bare map.
      if(!light||!shown||!options.gm&&cells[i]!=='2')return [0,0,0,0];
      return [...NIGHT,Math.round(SHADE[who][+light[i]||0]*255)] as [number,number,number,number];
    });
    this.shade.texture.source.update();
    this.lines(cells,shown,who);
    // Still clouds also thin out over what the party discovers (a moment, then nothing moves); not with reduced motion.
    this.fading=changed&&shown&&!media('(prefers-reduced-motion: reduce)');
    if(this.fading){this.from.cover.set(this.now.cover);this.from.mask.set(this.now.mask);this.fadeStart=performance.now();}
    else{this.now.cover.set(this.goal.cover);this.now.mask.set(this.goal.mask);}
    this.app.canvas.dataset.fading=this.fading?'1':'0';
    this.levels();
    this.drawn=true;this.stats.draws++;
    this.run();
  }
  /** Paints the cover and the clouds' mask from the current amounts. */
  levels(){
    const count=this.host.columns*this.host.rows;
    // Clouds where some are left (unexplored cells, or cells they are leaving); the night greys the explored ones.
    paint(this.canvases.cover,count,i=>{const [r,g,b]=this.now.mask[i]>0?CLOUD:NIGHT;return [r,g,b,Math.round(this.now.cover[i]*255)];});
    // The clouds only drift over the unexplored cells (white: the mask works the same on its colour or its alpha).
    paint(this.canvases.mask,count,i=>{const a=Math.round(this.now.mask[i]*255);return [a,a,a,a];});
    this.cover.texture.source.update();this.mask.texture.source.update();
    this.cloud.visible=this.now.mask.some(v=>v>0);
  }
  /** EX-DA-3: fine hexagons along the edge of the discovered area; CB-DA-1: a light line around what is visible. */
  lines(cells:string,shown:boolean,who:'gm'|'player'){
    const {cell,columns,rows}=this.host,width=columns*cell,height=rows*cell;
    this.hexes.clear();this.sight.clear();
    let hexes=0,edges=0;
    if(shown){
      const at=(x:number,y:number)=>x<0||y<0||x>=width||y>=height?null:cells[Math.floor(y/cell)*columns+Math.floor(x/cell)];
      // Pointy-top hexagons; on a region they are the map's own grid (DA lot 2, radius one cell).
      const r=this.view.region?cell:cell*.5,w=Math.sqrt(3)*r;
      for(let j=0,y=r;y<height+r;j++,y+=1.5*r)for(let x=j%2?0:w/2;x<width+r;x+=w){
        const here=at(x,y);
        if(here===null||here==='0')continue;
        let edge=false;
        for(let k=0;k<6&&!edge;k++)edge=at(x+w*Math.cos(k*Math.PI/3),y+w*Math.sin(k*Math.PI/3))==='0';
        if(!edge)continue;
        hexes++;
        for(let k=0;k<6;k++){const a=(60*k-90)*Math.PI/180,px=x+r*Math.cos(a),py=y+r*Math.sin(a);if(k)this.hexes.lineTo(px,py);else this.hexes.moveTo(px,py);}
        this.hexes.closePath();
      }
      if(hexes)this.hexes.stroke({width:1,color:TEXT,alpha:LINES[this.view.region?'hex':'square'][who]});
      if(this.view.sight){
        for(let y=0;y<rows;y++)for(let x=0;x<columns;x++){
          if(cells[y*columns+x]!=='2')continue;
          const side=(dx:number,dy:number)=>{const nx=x+dx,ny=y+dy;return nx>=0&&ny>=0&&nx<columns&&ny<rows&&cells[ny*columns+nx]!=='2';};
          if(side(1,0)){this.sight.moveTo((x+1)*cell,y*cell).lineTo((x+1)*cell,(y+1)*cell);edges++;}
          if(side(-1,0)){this.sight.moveTo(x*cell,y*cell).lineTo(x*cell,(y+1)*cell);edges++;}
          if(side(0,1)){this.sight.moveTo(x*cell,(y+1)*cell).lineTo((x+1)*cell,(y+1)*cell);edges++;}
          if(side(0,-1)){this.sight.moveTo(x*cell,y*cell).lineTo((x+1)*cell,y*cell);edges++;}
        }
        if(edges)this.sight.stroke({width:1.5,color:TEXT,alpha:LINES.sight[who]});
      }
    }
    this.app.canvas.dataset.hexes=String(hexes);this.app.canvas.dataset.sight=String(edges);
  }
  get drifting(){return this.cloud.visible&&this.stats.tier!=='fixed';}
  /** Frames only while the clouds drift or thin out: still clouds cost nothing (a phone's battery, §7). */
  run(){
    if(this.drifting||this.fading){if(!this.app.ticker.started){this.window=null;this.app.ticker.start();}}
    else{this.app.ticker.stop();this.app.render();}
  }
  frame(ms:number){
    if(this.fading){
      // By the clock, not by frames: a slow device sees fewer steps, never a longer dissipation.
      const t=Math.min(1,(performance.now()-this.fadeStart)/DISSIPATE),eased=t*t*(3-2*t);
      for(const key of ['cover','mask'] as const){
        const now=this.now[key],from=this.from[key],goal=this.goal[key];
        for(let i=0;i<now.length;i++)now[i]=from[i]+(goal[i]-from[i])*eased;
      }
      this.levels();
      if(t>=1){this.fading=false;this.app.canvas.dataset.fading='0';}
    }
    if(this.drifting){
      const wind=ms*DRIFT*this.host.cell;
      this.billows.tilePosition.x+=wind/24;this.billows.tilePosition.y+=wind/60;
      this.wisps.tilePosition.x+=wind/12;this.wisps.tilePosition.y+=wind/40;
      this.measure(performance.now());
    }
    if(!this.drifting&&!this.fading){this.app.ticker.stop();this.app.render();}
  }
  /** Frames per second of the drift; a device that cannot keep its rate gets still clouds (§7: 30 i/s on a phone,
   * 60 on the TV and PCs). Two slow seconds in a row, so that one hiccup does not freeze them for the evening. */
  measure(now:number){
    this.stats.frames++;
    if(!this.window){this.window={start:now,frames:0};return;}
    this.window.frames++;
    const span=now-this.window.start;
    if(span<1000)return;
    this.stats.fps=Math.round(this.window.frames*1000/span);
    this.window={start:now,frames:0};
    this.app.canvas.dataset.fps=String(this.stats.fps);
    this.low=this.stats.fps<this.stats.target*.8?this.low+1:0;
    if(this.low>=2&&this.stats.tier!=='fixed'){
      this.stats.tier='fixed';this.stats.downgrades++;this.low=0;
      Object.assign(this.app.canvas.dataset,{tier:'fixed',downgrades:String(this.stats.downgrades)});this.run();
    }
  }
  destroy(){this.app.destroy(true,{children:true,texture:true});}
}

export async function createFog(host:FogHost,options:FogOptions,settings?:{tier?:Tier;target?:number}){return new Fog(host,options,settings).init();}
