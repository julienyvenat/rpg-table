import {createRoot} from 'react-dom/client';
import {Play} from './pages/Play';
import {Tv} from './pages/Tv';
import './charte.css';
import './title-fonts.css';
import './style.css';
import {PresentationView} from './components/PresentationView';
// Runtime import is local and remains a separately reusable package asset.
// /screen: the GM's public presentation stage (scene, music, voice, NPC card); /tv: the paired shared TV.
if(location.pathname.endsWith('/screen'))createRoot(document.getElementById('root')!).render(<PresentationView session={location.pathname.split('/')[2]} immersive/>);
else import('/static/battlemap.js' as string).then(()=>createRoot(document.getElementById('root')!).render(location.pathname.endsWith('/tv')?<Tv/>:<Play/>));
