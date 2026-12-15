/** Player phone or GM tablet: the server decides the role; the GM decides the mode. */
import {Gate} from '../components/Gate';
import {useTable} from '../hooks/useTable';
import {GmView} from './GmView';
import {PlayerView} from './PlayerView';
import {useOpenTiming} from '../timings';

export function Play(){
  const table=useTable();
  const {context,game}=table;
  useOpenTiming(Boolean(game.snapshot&&context?.table_ready&&context.presence_ready),Boolean(context&&!context.table_ready),game.transient);
  // A changed identity (browser-context recovery) remounts the screen: drafts, chat history and AI recovery start over.
  const key=table.me?.subject;
  return <Gate table={table}>{table.context?.role==='gm'?<GmView key={key} table={table}/>:<PlayerView key={key} table={table}/>}</Gate>;
}
