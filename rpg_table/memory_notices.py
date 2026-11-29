"""Mémoire de campagne (CDC « Mémoire de campagne », lot 1 : MC-2, MC-4) : la table prévient rpg-gm-agents de chaque fin
de scène et, pour un MJ humain, de la séance elle-même, pour que la mémoire soit relevée par lots sans action du MJ.

- MJ IA (session du MJ IA liée) : `POST /sessions/{séance MJ IA}/memory/scene-end`, au nom du MJ qui change la scène.
- MJ humain : `POST /hub-sessions/{séance}/memory/scene-end`, au nom de la table ; gm-agents relève alors le journal
  de la séance du hub.
La scène est le titre de scène de la table. Jamais attendu ni bloquant : envoyé en tâche de fond, échecs ignorés (le
rattrapage de gm-agents relit la transcription ou le journal plus tard).
"""
import asyncio


class MemoryNotices:
    def __init__(self, rooms):
        self.rooms = rooms
        self.tasks = set()

    def send(self, session, context, subject, rid, *, scene=None, next_scene=None):
        body = {key: value.strip()[:200] for key, value in (('scene_ref', scene), ('next_scene_ref', next_scene))
                if isinstance(value, str) and value.strip()}
        link = self.rooms.store.agent_link(session)
        if link is not None and link.status == 'ready' and link.gm_session_id:
            path, body = f'/sessions/{link.gm_session_id}/memory/scene-end', body | {'subject_sub': subject}
        elif context.get('gm_type') == 'human':
            path = f'/hub-sessions/{session}/memory/scene-end'
        else:
            return None
        task = asyncio.get_running_loop().create_task(self.post(path, body, rid))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def post(self, path, body, rid):
        try:
            await self.rooms.agents.client.request('POST', path, rid, body=body)
        except Exception:  # noqa: BLE001 - la partie ne dépend jamais de la mémoire
            pass

    async def drain(self):
        while self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)
