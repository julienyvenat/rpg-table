/** Page santé, lot 3 (SA-1 à SA-3) : voyant discret de la plateforme sur les écrans de la table, reçu par l'événement
 * `health.status` (à la connexion puis à chaque changement). Hors du vert, la phrase simple FR + EN s'affiche ; le
 * message manuel de l'admin aussi, jusqu'à sa date de fin. Rien avant le premier événement : jamais un faux vert. */
type Lang='fr'|'en';
export type HealthStatus={level:'green'|'orange'|'red'|'unknown';message:{fr:string;en:string};notice:{text:string;ends_at:string}|null};
const LABEL={fr:'État de la plateforme',en:'Platform status'};

export function HealthLight({health,lang}:{health:HealthStatus|null;lang:Lang}){
  if(!health||!health.message)return null;
  const phrase=health.message[lang]||health.message.fr;
  const notice=health.notice&&Date.parse(health.notice.ends_at)>Date.now()?health.notice:null;
  return <span className={'health health-'+health.level} role="status" aria-label={LABEL[lang]+' : '+phrase} title={phrase}>
    <span className="health-dot" aria-hidden="true"/>{health.level!=='green'&&<span className="health-text">{phrase}</span>}
    {notice&&<span className="health-notice">{notice.text}</span>}</span>;
}
