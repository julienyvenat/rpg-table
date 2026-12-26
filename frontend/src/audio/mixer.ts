/** Pupitre d'ambiance, lot 1 : le mixeur d'un écran (TV ou appareil d'un joueur à distance).
 * Bus musique et bruitages (Web Audio), un étage de ducking sur la musique, niveau de la voix ; fondus de FADE_S
 * secondes entre deux musiques, jamais de coupure sèche (PA-3). La musique baisse dès qu'une voix commence (PA-7,
 * < 200 ms) et remonte après sa fin. Toute panne audio est avalée : sans son, la partie continue (CDC §7).
 * Les éléments audio sont créés et débloqués une fois, dans le geste « Activer le son » (iOS refuse ensuite un
 * élément neuf), puis réutilisés : trois pour la musique (deux changements rapprochés gardent leur fondu), quatre pour les bruitages. */
export type Levels={music:number;sfx:number;voice:number};

export const FADE_S=3;
export const DUCK_GAIN=0.25;          // ≈ −12 dB sous une voix
const ATTACK=0.03,HOLD=0.3,RELEASE=0.25; // constantes de temps (s) : 95 % de la baisse en ≈ 90 ms
const RAMP=0.05;
// WAV muet de 1 échantillon : joué dans le geste pour débloquer chaque élément.
const SILENT='data:audio/wav;base64,UklGRiYAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQIAAAAAAA==';

type Channel={element:HTMLAudioElement;gain:GainNode|null;src:string|null;timer?:ReturnType<typeof setTimeout>};

class Mixer{
  private context:AudioContext|null=null;
  private music:GainNode|null=null;
  private sfx:GainNode|null=null;
  private duck:GainNode|null=null;
  private decks:Channel[]=[];
  private shots:Channel[]=[];
  private current:Channel|null=null;
  private next=0;
  private voices=0;
  private enabled=false;
  /** Vrai une fois le son débloqué par un geste sur cette page (sinon l'écran propose « Activer le son »). */
  primed=false;
  levels:Levels={music:70,sfx:80,voice:100};
  /** Voix en cours et instant (performance.now) du début de la dernière : mesure du délai de baisse par les tests. */
  ducking={voices:0,started:0};

  private channel(bus:GainNode|null):Channel{
    const element=new Audio();element.preload='auto';
    let gain:GainNode|null=null;
    if(this.context&&bus){
      try{gain=this.context.createGain();gain.gain.value=0;this.context.createMediaElementSource(element).connect(gain);gain.connect(bus);}
      catch{gain=null;}
    }
    return {element,gain,src:null};
  }

  private graph(){
    if(this.context||this.decks.length)return;
    try{
      const Context=window.AudioContext||(window as any).webkitAudioContext;
      if(Context){
        const context:AudioContext=new Context();
        this.music=context.createGain();this.sfx=context.createGain();this.duck=context.createGain();
        this.music.connect(this.duck);this.duck.connect(context.destination);this.sfx.connect(context.destination);
        // Une voix commencée avant l'activation du son (chat vocal, CV-5) baisse déjà la musique.
        this.duck.gain.value=this.voices?DUCK_GAIN:1;
        this.context=context;
      }
    }catch{this.context=null;}
    this.decks=[0,1,2].map(()=>this.channel(this.music));
    this.shots=[0,1,2,3].map(()=>this.channel(this.sfx));
    for(const shot of this.shots)if(shot.gain)shot.gain.gain.value=1;
    this.apply();
  }

  /** `gesture` : appelé dans le clic « Activer le son » ; débloque le contexte et chaque élément audio. */
  enable(gesture=false){
    this.enabled=true;
    this.graph();
    this.context?.resume().catch(()=>{});
    if(gesture&&!this.primed){
      this.primed=true;
      for(const channel of [...this.decks,...this.shots]){
        if(channel.src)continue;
        channel.element.src=SILENT;
        channel.element.play().then(()=>{if(!channel.src)channel.element.pause();}).catch(()=>{});
      }
    }
    this.current?.element.play().catch(()=>{});
  }

  disable(){
    this.enabled=false;
    this.setMusic(null);
  }

  setLevels(levels:Levels){this.levels={...levels};this.apply();}

  private apply(){
    const context=this.context;
    if(context&&this.music&&this.sfx){
      this.music.gain.setTargetAtTime(this.levels.music/100,context.currentTime,RAMP);
      this.sfx.gain.setTargetAtTime(this.levels.sfx/100,context.currentTime,RAMP);
      return;
    }
    // Sans Web Audio : volume des éléments (sans fondu ni ducking).
    for(const deck of this.decks)deck.element.volume=this.levels.music/100;
    for(const shot of this.shots)shot.element.volume=this.levels.sfx/100;
  }

  /** Volume d'une voix (0..1) : le curseur « voix » de cet écran. */
  voiceVolume(){return Math.max(0,Math.min(1,this.levels.voice/100));}

  /** Point d'entrée générique « une voix commence » (narrateur, PNJ, chuchotement). */
  voiceStart(){
    this.voices++;
    this.ducking={voices:this.voices,started:performance.now()};
    const context=this.context;
    if(!context||!this.duck)return;
    const now=context.currentTime;
    this.duck.gain.cancelScheduledValues(now);
    this.duck.gain.setTargetAtTime(DUCK_GAIN,now,ATTACK);
  }

  /** « Une voix finit » : la musique remonte après un court maintien, si plus aucune voix ne parle. */
  voiceEnd(){
    this.voices=Math.max(0,this.voices-1);
    this.ducking={...this.ducking,voices:this.voices};
    const context=this.context;
    if(this.voices||!context||!this.duck)return;
    const now=context.currentTime;
    this.duck.gain.cancelScheduledValues(now);
    this.duck.gain.setTargetAtTime(1,now+HOLD,RELEASE);
  }

  private ramp(channel:Channel,target:number){
    const context=this.context;
    if(!context||!channel.gain)return;
    const now=context.currentTime,gain=channel.gain.gain;
    gain.cancelScheduledValues(now);gain.setValueAtTime(gain.value,now);gain.linearRampToValueAtTime(target,now+FADE_S);
  }

  /** Change de musique en fondu croisé ; null coupe la musique en fondu. Même source : rien ne change. */
  setMusic(src:string|null){
    if((this.current?.src||null)===src)return;
    const old=this.current;
    this.current=null;
    if(old&&!old.gain){old.element.pause();old.src=null;}  // sans Web Audio : pas de fondu possible
    else if(old){
      this.ramp(old,0);
      clearTimeout(old.timer);
      old.timer=setTimeout(()=>{if(this.current!==old){old.element.pause();old.src=null;}},FADE_S*1000+100);
    }
    if(!src||!this.enabled)return;
    try{
      this.graph();
      const deck=this.decks[this.next];this.next=(this.next+1)%this.decks.length;
      clearTimeout(deck.timer);
      if(deck.gain){deck.gain.gain.cancelScheduledValues(0);deck.gain.gain.value=0;}
      deck.src=src;deck.element.loop=true;deck.element.src=src;
      // Le fondu d'entrée part quand la lecture commence vraiment, pas pendant le chargement (sinon coupure sèche).
      deck.element.onplaying=()=>{if(this.current===deck&&deck.gain&&deck.gain.gain.value<0.01)this.ramp(deck,1);};
      this.current=deck;
      deck.element.play().catch(()=>{});
    }catch{this.current=null;}
  }

  /** Bruitage joué une fois sur le bus « bruitages », sur l'élément libre suivant. */
  playSfx(src:string){
    if(!this.enabled)return;
    try{
      this.graph();
      const shot=this.shots.find(s=>!s.src||s.element.ended||s.element.paused)||this.shots[0];
      shot.src=src;shot.element.loop=false;shot.element.src=src;
      shot.element.onended=()=>{shot.src=null;};
      shot.element.play().catch(()=>{shot.src=null;});
    }catch{/* son en panne : la partie continue */}
  }

  /** Sortie des sons synthétisés de l'écran (`playCue`, fx.ts) quand le son d'ambiance est actif : le bus « bruitages »,
   * pour que son curseur les règle aussi (PA-5). Null sinon : `playCue` garde son propre contexte. */
  cueOutput(){return this.enabled&&this.context&&this.sfx?{context:this.context,bus:this.sfx as AudioNode}:null;}

  /** Lecture de l'état du mixeur, pour les tests et le diagnostic. */
  probe(){
    return {enabled:this.enabled,primed:this.primed,music:this.current?.src||null,levels:this.levels,
      gains:{music:this.music?.gain.value??null,sfx:this.sfx?.gain.value??null,duck:this.duck?.gain.value??null,
        track:this.current?.gain?.gain.value??null},ducking:this.ducking,state:this.context?.state||null,
      sfx:this.shots.filter(s=>s.src).map(s=>s.src)};
  }
}

export const mixer=new Mixer();
(window as any).rpgAmbiance=mixer;
