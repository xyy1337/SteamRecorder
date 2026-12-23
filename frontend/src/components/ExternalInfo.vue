<script setup>
    import { ExternalLink } from '@lucide/vue';

    const { steamid } = defineProps({ steamid: { type: String, required: true } });
    const LINKS = [
        ['CSRep', `https://csrep.gg/player/${steamid}`], ['CSStats', `https://csstats.gg/player/${steamid}`],
        ['Leetify', `https://leetify.com/app/profile/${steamid}`], ['FACEIT Finder', `https://faceitfinder.com/profile/${steamid}`],
        ['SteamDB', `https://steamdb.info/calculator/${steamid}/`], ['SteamLadder', `https://steamladder.com/profile/${steamid}/`],
        ['SteamID.uk', `https://steamid.uk/profile/${steamid}`]
    ];
</script>

<template>
    <ul class="mt-4 flex flex-wrap gap-2.5">
        <li v-for="[name, url] in LINKS" :key="name"><a :href="url" target="_blank" rel="noreferrer" class="hover:bg-accent hover:border-primary/40 flex items-center gap-1.5 rounded-xl border border-border bg-card/60 px-3.5 py-2 text-sm transition-colors">{{ name }}<ExternalLink class="text-muted-foreground size-3.5" aria-hidden="true" /></a></li>
    </ul>
</template>
