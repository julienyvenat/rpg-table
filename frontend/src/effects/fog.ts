/** Clouds, grey explored areas, shadows and light on the battlemap (CDC « Murs, portes, vision et éclairage », lot 7 :
 * MV-11, MV-13, MV-28 ; CDC Direction artistique, lot 4, which alone decides the final look).
 * Drawing only: the server already computed what this screen may see. It sends one character per cell, `vision.cells`
 * (0 unexplored, 1 explored out of sight, 2 visible) and `vision.light` (0 darkness, 1 dim, 2 bright); nothing hidden
 * reaches the browser, so nothing here can reveal it. Players and the TV get opaque clouds; the GM, who sees everything,
 * gets them semi-transparent and may switch them off. Part of the effects bundle (one PixiJS for both). */
import {Application,Container,Sprite,Texture,TilingSprite} from 'pixi.js';
import {deviceTier,targetFps} from './engine';
import type {Tier} from './engine';

export type FogHost={board:HTMLElement;cell:number;columns:number;rows:number};
export type FogView={cells:string;light?:string|null};
export type FogOptions={gm:boolean;clouds:boolean};
export type FogStats={tier:Tier;target:number;fps:number|null;frames:number;draws:number;downgrades:number};

// Night of the charte (#0b0c16) for clouds and shadows; light grey wisps drift over the unexplored areas.
const NIGHT=[11,12,22],WISP=[200,204,222];
// Opacity of a cell's cover by state (0, 1, 2) and of its shadow by light (0, 1, 2), for players and for the GM.
const COVER={player:[1,.55,0],gm:[.45,.22,0]};
const SHADE={player:[.6,.3,0],gm:[.42,.18,0]};
const DRIFT=.012; // cells per millisecond: a slow wind

/** A seamless value-noise texture for the clouds, drawn once. */
function noise(size=128){
  const canvas=document.createElement('canvas');canvas.width=canvas.height=size;
  const g=canvas.getContext('2d')!,image=g.createImageData(size,size);
  const grid=(n:number)=>{const v=new Float32Array(n*n);for(let i=0;i<v.length;i++)v[i]=Math.random();return v;};
  const octaves=[[4,.5],[8,.3],[16,.2]].map(([n,w])=>({n,w,v:grid(n)}));
  const smooth=(t:number)=>t*t*(3-2*t);
  for(let y=0;y<size;y++)for(let x=0;x<size;x++){
    let value=0;
    for(const {n,w,v} of octaves){
      const fx=x/size*n,fy=y/size*n,x0=Math.floor(fx),y0=Math.floor(fy),tx=smooth(fx-x0),ty=smooth(fy-y0);
      const at=(i:number,j:number)=>v[((j%n)*n)+(i%n)];
      const top=at(x0,y0)*(1-tx)+at(x0+1,y0)*tx,bottom=at(x0,y0+1)*(1-tx)+at(x0+1,y0+1)*tx;
      value+=(top*(1-ty)+bottom*ty)*w;
    }
    const k=(y*size+x)*4,alpha=Math.max(0,Math.min(1,(value-.42)*2.2));
    image.data[k]=WISP[0];image.data[k+1]=WISP[1];image.data[k+2]=WISP[2];image.data[k+3]=Math.round(alpha*150);
  }
  g.putImageData(image,0,0);
  return canvas;
}

/** One pixel per cell; drawn stretched with linear filtering, so that edges fade over a cell like soft shadows. */
function cellCanvas(columns:number,rows:number){const c=document.createElement('canvas');c.width=columns;c.height=rows;return c;}
function cellTexture(canvas:HTMLCanvasElement){const texture=Texture.from(canvas);texture.source.scaleMode='linear';return texture;}

export class Fog{
  app=new Application();host:FogHost;view:FogView={cells:''};options:FogOptions;stats:FogStats;
  layer=new Container();cover!:Sprite;wisps!:TilingSprite;mask!:Sprite;shade!:Sprite;
  canvases:{cover:HTMLCanvasElement;mask:HTMLCanvasElement;shade:HTMLCanvasElement};window:{start:number;frames:number}|null=null;low=0;
  constructor(host:FogHost,options:FogOptions,settings:{tier?:Tier;target?:number}={}){
    this.host=host;this.options=options;
    this.stats={tier:settings.tier||deviceTier(),target:settings.target||targetFps(),fps:null,frames:0,draws:0,downgrades:0};
    const {columns,rows}=host;
    this.canvases={cover:cellCanvas(columns,rows),mask:cellCanvas(columns,rows),shade:cellCanvas(columns,rows)};
  }
  async init(){
    const {board,cell,columns,rows}=this.host,width=columns*cell,height=rows*cell;
    // Soft content: no need for the device's full density; a phone draws at half resolution (§7, 30 i/s).
    const resolution=Math.min(this.stats.tier==='full'?1:.5,Math.sqrt(4e6/Math.max(1,width*height)));
    await this.app.init({width,height,backgroundAlpha:0,antialias:false,resolution,autoStart:false,sharedTicker:false,preference:'webgl'});
    const canvas=this.app.canvas;
    Object.assign(canvas.style,{position:'absolute',left:'0',top:'0',width:`${width}px`,height:`${height}px`,pointerEvents:'none'});
    canvas.className='vision-layer';canvas.setAttribute('aria-hidden','true');
    // Over the map image and the grid, under the tokens (the party always knows where its characters stand).
    const grid=board.querySelector('.grid');
    if(grid)grid.after(canvas);else board.prepend(canvas);
    this.cover=new Sprite(cellTexture(this.canvases.cover));
    this.shade=new Sprite(cellTexture(this.canvases.shade));
    this.mask=new Sprite(cellTexture(this.canvases.mask));
    for(const sprite of [this.cover,this.shade,this.mask]){sprite.width=width;sprite.height=height;}
    this.wisps=new TilingSprite({texture:Texture.from(noise()),width,height});
    this.wisps.tileScale.set(cell*6/128);
    this.wisps.mask=this.mask;
    this.layer.addChild(this.shade,this.cover,this.wisps,this.mask);
    this.app.stage.addChild(this.layer);
    if(this.stats.target<60)this.app.ticker.maxFPS=this.stats.target;
    this.app.ticker.add(ticker=>this.frame(ticker.deltaMS));
    return this;
  }
  /** A new state from the server, or the GM switching the clouds: redraws the cell textures, then one frame. */
  update(view:FogView,options:FogOptions=this.options){
    this.view=view;this.options=options;
    const {columns,rows}=this.host,count=columns*rows,who=options.gm?'gm':'player';
    const cells=view.cells.length===count?view.cells:'0'.repeat(count);
    const light=view.light&&view.light.length===count?view.light:null;
    const paint=(canvas:HTMLCanvasElement,pixel:(i:number)=>[number,number,number,number])=>{
      const g=canvas.getContext('2d')!,image=g.createImageData(columns,rows);
      for(let i=0;i<count;i++){const [r,gr,b,a]=pixel(i),k=i*4;image.data[k]=r;image.data[k+1]=gr;image.data[k+2]=b;image.data[k+3]=a;}
      g.putImageData(image,0,0);
    };
    const shown=!options.gm||options.clouds;
    let unexplored=0;
    paint(this.canvases.cover,i=>{const state=+cells[i]||0;if(state===0)unexplored++;return [...NIGHT,shown?Math.round(COVER[who][state]*255):0] as [number,number,number,number];});
    // The wisps only drift over the unexplored cells (white: the mask works the same on its colour or its alpha).
    paint(this.canvases.mask,i=>[255,255,255,shown&&cells[i]==='0'?255:0]);
    // Shadows: what the light leaves dark. Players only learn the light of what they see; the GM, of the whole map.
    paint(this.canvases.shade,i=>{
      // The GM's switch takes the whole layer away: the bare map.
      if(!light||!shown||!options.gm&&cells[i]!=='2')return [0,0,0,0];
      return [...NIGHT,Math.round(SHADE[who][+light[i]||0]*255)] as [number,number,number,number];
    });
    for(const sprite of [this.cover,this.mask,this.shade])sprite.texture.source.update();
    this.wisps.visible=shown&&unexplored>0;
    this.stats.draws++;
    const moving=this.wisps.visible&&this.stats.tier!=='fixed';
    if(moving&&!this.app.ticker.started){this.window=null;this.app.ticker.start();}
    if(!moving){this.app.ticker.stop();this.app.render();}
  }
  frame(ms:number){
    this.wisps.tilePosition.x+=ms*DRIFT*this.host.cell/16;
    this.wisps.tilePosition.y+=ms*DRIFT*this.host.cell/40;
    this.measure(performance.now());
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
    if(this.low>=2&&this.stats.tier!=='fixed'){this.stats.tier='fixed';this.stats.downgrades++;this.low=0;this.app.ticker.stop();this.app.render();}
  }
  destroy(){this.app.destroy(true,{children:true,texture:true});}
}

export async function createFog(host:FogHost,options:FogOptions,settings?:{tier?:Tier;target?:number}){return new Fog(host,options,settings).init();}
