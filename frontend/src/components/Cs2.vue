<script setup>
    import { ExternalLink } from '@lucide/vue';
    import { computed, onMounted, ref } from 'vue';
    import { Badge } from '@/components/ui/badge';
    import LeetifyBadge from './LeetifyBadge.vue';
    import { api } from '@/lib/api';
    import { mapName, outcomeName, premierTier, rankInfo, ratio, sourceName } from '@/lib/cs2';
    import { ago, clock, day } from '@/lib/format';
    import { t } from '@/lib/i18n';
    import LoadState from './LoadState.vue';

    const props = defineProps({ steamid: { type: String, required: true }, isTarget: { type: Boolean, default: true } });
    const profileUrl = computed(() => `https://leetify.com/app/profile/${props.steamid}`);
    const matchUrl = (id) => `https://leetify.com/app/match-details/${id}`;
    const data = ref(null);
    const error = ref('');

    async function load() {
        error.value = '';
        try {
            data.value = await api(`/profiles/${props.steamid}/cs2`);
        } catch (err) {
            error.value = err.message;
        }
    }
    onMounted(async () => {
        if (!props.isTarget) {
            await api(`/profiles/${props.steamid}/peek`, { method: 'POST', body: { section: 'leetify' } }).catch(() => null);
        }
        await load();
    });

    const profile = computed(() => data.value?.profile ?? null);
    const matches = computed(() => data.value?.matches ?? []);
    const rows = computed(() => matches.value.map((m) => ({ ...m, rankInfo: rankInfo(m) })));
    const summary = computed(() => {
        const p = profile.value;
        if (!p || p.not_found) return [];
        const s = p.stats ?? {};
        return [
            [t('比赛场次'), p.total_matches != null ? Number(p.total_matches).toLocaleString() : '—'],
            [t('胜率'), ratio(p.winrate)],
            [t('爆头率'), ratio(s.accuracy_head)],
            [t('反应时间'), s.reaction_time_ms != null ? `${Math.round(s.reaction_time_ms)} ms` : '—'],
            [t('预瞄'), s.preaim != null ? Number(s.preaim).toFixed(1) : '—'],
            [t('瞄准评分'), p.rating?.aim != null ? Math.round(p.rating.aim) : '—'],
            [t('道具评分'), p.rating?.utility != null ? Math.round(p.rating.utility) : '—']
        ];
    });
    const ranks = computed(() => {
        const r = profile.value?.ranks ?? {};
        const out = [];
        if (r.premier != null) {
            const tier = premierTier(r.premier);
            out.push({ key: 'premier', text: `Premier ${Number(r.premier).toLocaleString()}`, style: { background: tier.bg, color: tier.fg, borderColor: tier.accent } });
        }
        if (r.leetify != null) out.push({ key: 'leetify', text: `${t('Leetify 评分')} ${Number(r.leetify).toFixed(1)}` });
        if (r.perfect_world != null) out.push({ key: 'perfect_world', text: `${t('完美平台')} ${Number(r.perfect_world).toLocaleString()}` });
        if (r.faceit != null) out.push({ key: 'faceit', text: `FACEIT ${r.faceit}${r.faceit_elo ? ` · ${Number(r.faceit_elo).toLocaleString()} ELO` : ''}` });
        if (r.renown != null) out.push({ key: 'renown', text: `Renown ${Number(r.renown).toLocaleString()}` });
        return out;
    });
    const ratingText = (v) => (v == null ? '—' : `${v >= 0 ? '+' : ''}${Number(v).toFixed(2)}`);
    const badgeVariant = (o) => (o === 'win' ? 'secondary' : 'outline');
</script>

<template>
    <LoadState v-if="!data" :error="error" @retry="load" />
    <p v-else-if="!data.has_key" class="text-muted-foreground py-6">
        {{ t('还没有填 Leetify API Key，填好之后才会读取 CS2 比赛记录。') }}
        <RouterLink to="/settings" class="underline underline-offset-2">{{ t('去设置') }}</RouterLink>
    </p>
    <template v-else>
        <p v-if="data.error" role="alert" class="text-warn my-3">{{ data.error }}</p>
        <p v-if="profile?.not_found" class="text-muted-foreground py-6">{{ t('Leetify 上没有这个玩家的数据，或者对方没有公开的 CS2 比赛记录。') }}</p>
        <p v-else-if="!profile && !matches.length" class="text-muted-foreground py-6">{{ t('还没有读到 Leetify 数据，稍后会自动重试。') }}</p>
        <template v-else>
            <template v-if="profile">
                <dl class="my-4 grid grid-cols-3 gap-x-4 gap-y-3 border-b pb-4 sm:grid-cols-4 lg:grid-cols-7">
                    <div v-for="[label, value] in summary" :key="label"><dt class="text-muted-foreground">{{ label }}</dt><dd class="text-xl font-semibold tabular-nums">{{ value }}</dd></div>
                </dl>
                <p v-if="ranks.length" class="mb-4 flex flex-wrap gap-2"><Badge v-for="r in ranks" :key="r.key" variant="outline" :style="r.style">{{ r.text }}</Badge></p>
                <p v-if="profile.privacy_mode === 'private'" class="text-muted-foreground mb-4">{{ t('对方把 Leetify 资料设为私密，只能看到部分数据。') }}</p>
            </template>
            <div v-if="matches.length" class="mb-2 flex items-center justify-between gap-3">
                <h2 class="font-semibold">{{ t('比赛记录') }}</h2>
                <LeetifyBadge :href="profileUrl" />
            </div>
            <table v-if="matches.length" class="w-full text-sm tabular-nums sm:text-base">
                <thead class="text-muted-foreground text-left">
                    <tr class="border-b">
                        <th class="py-2 pr-2 font-medium">{{ t('时间') }}</th>
                        <th class="pr-2 font-medium">{{ t('地图') }}</th>
                        <th class="pr-2 font-medium">{{ t('比分') }}</th>
                        <th class="pr-2 font-medium">{{ t('结果') }}</th>
                        <th class="pr-2 text-center font-medium">{{ t('段位') }}</th>
                        <th class="text-right font-medium">K/D/A</th>
                        <th class="hidden text-right font-medium sm:table-cell">ADR</th>
                        <th class="hidden text-right font-medium sm:table-cell">{{ t('爆头') }}</th>
                        <th class="text-right font-medium">{{ t('评分') }}</th>
                        <th class="w-6"><span class="sr-only">{{ t('Leetify 链接') }}</span></th>
                    </tr>
                </thead>
                <tbody>
                    <tr v-for="m in rows" :key="m.id" class="border-b last:border-b-0">
                        <td class="py-2 pr-2 whitespace-nowrap"><span class="block">{{ day(m.finished_at) }}</span><span class="text-muted-foreground block text-xs">{{ clock(m.finished_at) }}</span></td>
                        <td class="pr-2"><span class="block">{{ mapName(m.map_name) }}</span><span class="text-muted-foreground block text-xs">{{ t(sourceName(m.data_source, m.rank_type)) }}</span></td>
                        <td class="pr-2 whitespace-nowrap">{{ m.score_for }} : {{ m.score_against }}</td>
                        <td class="pr-2"><Badge :variant="badgeVariant(m.outcome)">{{ t(outcomeName(m.outcome)) }}</Badge></td>
                        <td class="pr-2 text-center">
                            <template v-if="m.rankInfo">
                                <img v-if="m.rankInfo.src" :src="m.rankInfo.src" :alt="m.rankInfo.title" :title="m.rankInfo.title" loading="lazy" class="inline-block h-6 w-auto max-w-12 align-middle" />
                                <span v-else :title="m.rankInfo.title" class="relative inline-flex skew-x-[-12deg] items-center overflow-hidden rounded-sm px-2 py-0.5 align-middle text-xs font-bold tabular-nums" :style="{ background: m.rankInfo.bg, color: m.rankInfo.fg }">
                                    <span class="absolute inset-y-0 left-0 w-1" :style="{ background: m.rankInfo.accent }" aria-hidden="true"></span>
                                    <span class="absolute inset-y-0 left-1.5 w-0.5" :style="{ background: m.rankInfo.accent }" aria-hidden="true"></span>
                                    <span class="relative pl-3">{{ m.rankInfo.text }}</span>
                                </span>
                            </template>
                            <span v-else class="text-muted-foreground">—</span>
                        </td>
                        <td class="text-right whitespace-nowrap">{{ m.kills }}/{{ m.deaths }}/{{ m.assists }}</td>
                        <td class="hidden text-right sm:table-cell">{{ m.adr != null ? Number(m.adr).toFixed(1) : '—' }}</td>
                        <td class="hidden text-right sm:table-cell">{{ m.hs_kills ?? '—' }}</td>
                        <td class="text-right">{{ ratingText(m.rating) }}</td>
                        <td class="pl-2 text-right">
                            <a :href="matchUrl(m.id)" target="_blank" rel="noreferrer" :title="t('在 Leetify 查看这场比赛')" :aria-label="t('在 Leetify 查看这场比赛')" class="text-muted-foreground hover:text-foreground inline-flex align-middle">
                                <ExternalLink class="size-4" aria-hidden="true" />
                            </a>
                        </td>
                    </tr>
                </tbody>
            </table>
            <p v-else class="text-muted-foreground py-6">{{ t('还没有读到比赛记录。') }}</p>
            <p class="text-muted-foreground mt-4">{{ t('比赛记录来自 Leetify，最多显示最近 100 场；新比赛会出现在动态里。') }}<template v-if="data.at"> {{ t('更新于 {time}', { time: ago(data.at) }) }}</template></p>
        </template>
    </template>
</template>
