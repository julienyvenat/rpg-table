/** Player phone or GM tablet: the server decides the role; the GM decides the mode. */
import {Gate} from '../components/Gate';
import {useTable} from '../hooks/useTable';
import {GmView} from './GmView';
import {PlayerView} from './PlayerView';

export function Play(){
  const table=useTable();
  // A changed identity (browser-context recovery) remounts the screen: drafts, chat history and AI recovery start over.
  const key=table.me?.subject;
  return <Gate table={table}>{table.context?.role==='gm'?<GmView key={key} table={table}/>:<PlayerView key={key} table={table}/>}</Gate>;
}
