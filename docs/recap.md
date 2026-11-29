# « Précédemment dans la campagne… » (mémoire de campagne, lot 2)

Le résumé joueurs est rédigé par rpg-gm-agents en fin de séance, à partir de la seule vue joueurs : il ne contient aucun
secret du MJ. La table ne voit jamais la mémoire complète de la campagne.

- **Lecture** : événement public `recap.published` (`payload` : `text`, `lang`, `session_ref`), une fois par séance.
  - MJ IA : lu d'office dès que le MJ IA est branché (« prépare-toi »). Sans résumé, ou rpg-gm-agents indisponible :
    rien n'est lu, la séance démarre ; retenté au « prépare-toi » suivant.
  - MJ humain : à son choix, `POST /api/v1/sessions/{id}/recap/read` (MJ, utilisateur ; une relance rend la même lecture).
- **Voix** : la télé le dit comme toute narration publique (voix Piper en direct de rpg-media, `voice.py`), sous-titre
  compris ; jamais sur un téléphone.
- **Consultation** : `GET /api/v1/sessions/{id}/recap` pour tout membre, joueurs compris, avant comme après la lecture
  (panneau « Précédemment dans la campagne… » de l'écran joueur et de la vue MJ).
- **Source** : rpg-gm-agents `GET /api/v1/sessions/{séance du MJ IA}/recap` (MJ IA lié) ou
  `GET /api/v1/campaigns/{uuid}/recap` (MJ humain), au nom du membre qui regarde (`subject_sub`).

## Relevé de la mémoire (lot 1) : ce que la table annonce
`rpg_table/memory_notices.py`, en tâche de fond, jamais attendu ni bloquant :
- chaque changement de titre de scène est une fin de scène : MJ IA → `POST /sessions/{séance MJ IA}/memory/scene-end`
  (au nom du MJ) ; MJ humain → `POST /hub-sessions/{séance}/memory/scene-end` (au nom de la table) ;
- MJ humain : « prépare-toi » sur une séance en cours annonce la séance ; gm-agents relève alors la mémoire dans le
  journal du hub, que la table alimente déjà (narrations, messages du canal aventure, jets).
