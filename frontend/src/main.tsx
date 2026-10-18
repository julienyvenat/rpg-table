import {createRoot} from 'react-dom/client';
import {Play} from './pages/Play';
import './style.css';
// Runtime import is local and remains a separately reusable package asset.
import('/static/battlemap.js' as string).then(()=>createRoot(document.getElementById('root')!).render(<Play/>));
