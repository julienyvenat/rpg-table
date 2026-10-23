import {createRoot} from 'react-dom/client';
import {Play} from './pages/Play';
import './style.css';
import {PresentationView} from './components/PresentationView';
// Runtime import is local and remains a separately reusable package asset.
if(location.pathname.endsWith('/screen'))createRoot(document.getElementById('root')!).render(<PresentationView session={location.pathname.split('/')[2]} immersive/>);
else import('/static/battlemap.js' as string).then(()=>createRoot(document.getElementById('root')!).render(<Play/>));
