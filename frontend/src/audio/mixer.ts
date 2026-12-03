/** Pupitre d'ambiance, lot 1 : le mixeur d'un écran (TV ou appareil d'un joueur à distance).
 * Bus musique et bruitages (Web Audio), un étage de ducking sur la musique, niveau de la voix ; fondus de FADE_S
 * secondes entre deux musiques, jamais de coupure sèche (PA-3). La musique baisse dès qu'une voix commence (PA-7,
 * < 200 ms) et remonte après sa fin. Toute panne audio est avalée : sans son, la partie continue (CDC §7). */
export type Levels={music:number;sfx:number;voice:number};

export const FADE_S=3;
export const DUCK_GAIN=0.25;          // ≈ −12 dB sous une voix
const ATTACK=0.03,HOLD=0.3,RELEASE=0.25; // constantes de temps (s) : 95 % de la baisse en ≈ 90 ms
const RAMP=0.05;

type Track={src:string;element:HTMLAudioElement;gain:GainNode|null};

class Mixer{
  private context:AudioContext|null=null;
  private music:GainNode|null=null;
  private sfx:GainNode|null=null;
  private duck:GainNode|null=null;
  private current:Track|null=null;
  private voices=0;
  private enabled=false;
  levels:Levels={music:70,sfx:80,voice:100};
  /** Voix en cours et instant (performance.now) du début de la dernière : mesure du délai de baisse par les tests. */
  ducking={voices:0,started:0};

  private graph(){
    if(this.context)return this.context;
    try{
      const Context=window.AudioContext||(window as any).webkitAudioContext;
      if(!Context)return null;
      const context:AudioContext=new Context();
      this.music=context.createGain();this.sfx=context.createGain();this.duck=context.createGain();
      this.music.connect(this.duck);this.duck.connect(context.destination);this.sfx.connect(context.destination);
      this.context=context;this.apply();
      return context;
    }catch{return null;}
  }

  /** Appelé au geste « Activer le son » : le navigateur n'autorise le son qu'après une interaction. */
  enable(){
    this.enabled=true;
    const context=this.graph();
    context?.resume().catch(()=>{});
    this.current?.element.play().catch(()=>{});
  }

  disable(){
    this.enabled=false;
    this.setMusic(null);
  }

  setLevels(levels:Levels){this.levels={...levels};this.apply();}

  private apply(){
    const context=this.context;
    if(!context||!this.music||!this.sfx)return;
    this.music.gain.setTargetAtTime(this.levels.music/100,context.currentTime,RAMP);
    this.sfx.gain.setTargetAtTime(this.levels.sfx/100,context.currentTime,RAMP);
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

  /** Change de musique en fondu croisé ; null coupe la musique en fondu. Même source : rien ne change. */
  setMusic(src:string|null){
    if((this.current?.src||null)===src)return;
    const old=this.current;
    this.current=null;
    if(old)this.fadeOut(old);
    if(!src||!this.enabled)return;
    try{
      const element=new Audio(src);element.loop=true;element.preload='auto';
      const context=this.graph();
      let gain:GainNode|null=null;
      if(context&&this.music){
        gain=context.createGain();gain.gain.value=0;
        context.createMediaElementSource(element).connect(gain);gain.connect(this.music);
        gain.gain.setValueAtTime(0,context.currentTime);
        gain.gain.linearRampToValueAtTime(1,context.currentTime+FADE_S);
      }else element.volume=this.levels.music/100;
      this.current={src,element,gain};
      element.play().catch(()=>{});
    }catch{this.current=null;}
  }

  private fadeOut(track:Track){
    const context=this.context;
    try{
      if(context&&track.gain){
        const now=context.currentTime;
        track.gain.gain.cancelScheduledValues(now);
        track.gain.gain.setValueAtTime(track.gain.gain.value,now);
        track.gain.gain.linearRampToValueAtTime(0,now+FADE_S);
      }
      setTimeout(()=>{track.element.pause();track.gain?.disconnect();},FADE_S*1000+100);
    }catch{track.element.pause();}
  }

  /** Bruitage joué une fois sur le bus « bruitages ». */
  playSfx(src:string){
    if(!this.enabled)return;
    try{
      const element=new Audio(src);
      const context=this.graph();
      if(context&&this.sfx)context.createMediaElementSource(element).connect(this.sfx);
      else element.volume=this.levels.sfx/100;
      element.play().catch(()=>{});
    }catch{/* son en panne : la partie continue */}
  }

  /** Lecture de l'état du mixeur, pour les tests et le diagnostic. */
  probe(){
    return {enabled:this.enabled,music:this.current?.src||null,levels:this.levels,
      gains:{music:this.music?.gain.value??null,sfx:this.sfx?.gain.value??null,duck:this.duck?.gain.value??null,
        track:this.current?.gain?.gain.value??null},ducking:this.ducking,state:this.context?.state||null};
  }
}

export const mixer=new Mixer();
(window as any).rpgAmbiance=mixer;
