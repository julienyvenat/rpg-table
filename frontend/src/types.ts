export type Context={session_id:string;subject:string;role:'gm'|'player';gm_type:'human'|'ai';session_state:string;voice_enabled:boolean;name:string;presence_ready:boolean;table_ready:boolean;agents_ready:boolean;agents_pending:boolean;character_ref:string|null;participants:{subject:string;role:string;character_ref:string|null}[]};
export type Me={subject:string;expires_at:number;csrf_token:string;hub_origin:string};
export type Snapshot={version:number;last_seq:number;phase:string;map:{width:number;height:number;cell_size:number;asset_ref:string|null};tokens:any[];combat:any;[key:string]:any};
export type Event={type:string;event_id?:string;seq?:number;payload:any;request_id?:string;[key:string]:any};
