/** Player phone or GM tablet: the server decides the role; the GM decides the mode. */
import {Gate} from '../components/Gate';
import {useTable} from '../hooks/useTable';
import {GmView} from './GmView';
import {PlayerView} from './PlayerView';

export function Play(){
  const table=useTable();
  return <Gate table={table}>{table.context?.role==='gm'?<GmView table={table}/>:<PlayerView table={table}/>}</Gate>;
}
