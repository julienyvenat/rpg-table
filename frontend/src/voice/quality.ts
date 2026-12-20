/** Chat vocal, lot 4 (CDC Chat vocal, CV-13) : juge si la connexion tient pour la voix, d'après les statistiques WebRTC
 *  (`getStats` : perte, gigue, aller-retour) et l'état ICE. Seuils et hystérésis : docs/voice-chat.md. */
export type Quality='ok'|'weak'|'lost';
export type LinkStats={state:string;received:number;lost:number;jitter:number|null;rtt:number|null};

/** Une mesure toutes les 2 s ; le repli à l'écrit n'est décidé qu'après 3 mesures mauvaises de suite (6 s). */
export const INTERVAL_MS=2000;
export const THRESHOLDS={loss:.15,jitter_s:.1,rtt_s:.8,bad_rounds:3,minimum_packets:10,ice_lost_ms:5000};

export class QualityMonitor{
  private before=new Map<string,{received:number;lost:number}>();
  private bad=0;
  private down:number|null=null;

  /** Une connexion est mauvaise si, depuis la mesure précédente, elle perd trop de paquets (ou ne reçoit plus rien alors
   *  qu'elle recevait), ou si la gigue ou l'aller-retour dépasse le seuil. */
  private weak(id:string,row:LinkStats){
    const last=this.before.get(id);this.before.set(id,{received:row.received,lost:row.lost});
    if(row.jitter!==null&&row.jitter>=THRESHOLDS.jitter_s||row.rtt!==null&&row.rtt>=THRESHOLDS.rtt_s)return true;
    if(!last)return false;
    const received=row.received-last.received,lost=Math.max(0,row.lost-last.lost);
    if(received<=0&&last.received>0)return true;  // le son ne passe plus du tout
    return received+lost>=THRESHOLDS.minimum_packets&&lost/(received+lost)>=THRESHOLDS.loss;
  }

  /** Verdict d'une ronde de mesures. `lost` : toutes les connexions sont coupées (ICE `failed`, ou `disconnected` depuis
   *  5 s) ; `weak` : toutes celles qui portent du son sont mauvaises, 3 rondes de suite. Une seule connexion mauvaise
   *  parmi d'autres n'y suffit pas : c'est alors le pair, pas cet écran, qui est en difficulté (il se coupe lui-même). */
  round(links:Record<string,LinkStats>,now:number):Quality{
    const rows=Object.entries(links);
    for(const id of [...this.before.keys()])if(!links[id])this.before.delete(id);
    if(rows.length&&rows.every(([,row])=>row.state==='failed'||row.state==='disconnected'||row.state==='closed')){
      if(rows.some(([,row])=>row.state==='failed'))return'lost';
      this.down??=now;
      if(now-this.down>=THRESHOLDS.ice_lost_ms)return'lost';
    }else this.down=null;
    const judged=rows.filter(([,row])=>row.state==='connected');
    const verdicts=judged.map(([id,row])=>this.weak(id,row));
    this.bad=judged.length&&verdicts.every(Boolean)?this.bad+1:0;
    return this.bad>=THRESHOLDS.bad_rounds?'weak':'ok';
  }
}
