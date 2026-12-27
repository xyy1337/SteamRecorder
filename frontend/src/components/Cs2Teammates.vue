<script setup>
    import { ExternalLink } from '@lucide/vue';
    import { onMounted, onUnmounted, ref } from 'vue';
    import { Badge } from '@/components/ui/badge';
    import { api } from '@/lib/api';
    import { sourceName } from '@/lib/cs2';
    import { day, duration } from '@/lib/format';
    import { t } from '@/lib/i18n';
    import LoadState from './LoadState.vue';
    import Person from './Person.vue';

    const props = defineProps({ steamid: { type: String, required: true }, isTarget: { type: Boolean, default: true } });
    const rows = ref(null);
    const error = ref('');
    const toppingUp = ref(false);
    const remaining = ref(0);
    const blocked = ref(false);
    let stopped = false;
    onUnmounted(() => { stopped = true; });
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));

    async function load() {
        error.value = '';
        try {
            rows.value = await api(`/profiles/${props.steamid}/cs2-teammates`);
        } catch (err) {
            error.value = err.message;
        }
    }
    onMounted(async () => {
        if (!props.isTarget) {
            await api(`/profiles/${props.steamid}/peek`, { method: 'POST', body: { section: 'leetify' } }).catch(() => null);
        }
        await load();
        // 每次小批补几场队友详情，边加载边显示；触发 Leetify 网页限流暂停就停手
        toppingUp.value = true;
        try {
            for (let i = 0; i < 30 && !stopped; i++) {
                const st = await api(`/profiles/${props.steamid}/peek`, { method: 'POST', body: { section: 'teammates', batch: 4 } }).catch(() => null);
                if (!st || stopped) break;
                remaining.value = st.teammates_pending;
                blocked.value = Boolean(st.teammates_blocked);
                await load();
                if (st.teammates_blocked || st.teammates_paused || st.teammates_pending === 0) break;
                await wait(400);
            }
        } finally {
            toppingUp.value = false;
        }
    });
</script>

<template>
    <LoadState v-if="!rows" :error="error" @retry="load" />
    <p v-if="blocked" class="text-muted-foreground py-3" role="status">{{ t('Leetify 暂时无法读取队友详情，已保存的数据仍会显示。') }}</p>
    <p v-if="rows && !rows.length && !blocked" class="text-muted-foreground py-6">{{ t('还没有读到 CS 队友数据。') }}</p>
    <template v-if="rows && rows.length">
        <div class="mb-2 flex items-center justify-between gap-3">
            <h2 class="font-semibold">{{ t('CS 队友') }}</h2>
            <span class="text-muted-foreground text-xs">{{ toppingUp && remaining > 0 ? t('正在补充队友比赛数据…') : t('来自 Leetify 最近 100 场比赛（同队 2 场及以上）') }}</span>
        </div>
        <div class="overflow-x-auto">
            <table class="w-full text-sm tabular-nums sm:text-base">
                <thead class="text-muted-foreground text-left">
                    <tr class="border-b">
                        <th class="py-2 pr-2 font-medium">{{ t('队友') }}</th>
                        <th class="pr-2 text-right font-medium">{{ t('同队场次') }}</th>
                        <th class="pr-2 text-right font-medium">{{ t('胜率') }}</th>
                        <th class="pr-2 text-right font-medium">{{ t('一起玩时长') }}</th>
                        <th class="hidden text-right font-medium sm:table-cell">{{ t('最近同队') }}</th>
                        <th class="w-6"><span class="sr-only">{{ t('Steam 主页') }}</span></th>
                    </tr>
                </thead>
                <tbody>
                    <tr v-for="p in rows" :key="p.steamid" class="border-b last:border-b-0">
                        <td class="py-2 pr-2">
                            <div class="flex items-start gap-2.5">
                                <Person :person="{ name: p.name, avatar: p.avatar }" size="size-8" :dot="false" />
                                <div class="min-w-0">
                                    <RouterLink :to="`/u/${p.steamid}`" class="font-medium hover:underline">{{ p.name }}</RouterLink>
                                    <div v-if="p.third_party?.length" class="text-muted-foreground mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs">
                                        <template v-for="src in p.third_party" :key="src">
                                            <Badge variant="outline" class="px-1.5 py-0 text-[10px]">{{ t(sourceName(src)) }}</Badge>
                                            <span class="break-all">{{ p.platform_names?.[src] || p.name }}<span class="opacity-70"> · Steam {{ p.steamid }}</span></span>
                                        </template>
                                    </div>
                                </div>
                            </div>
                        </td>
                        <td class="pr-2 text-right">{{ p.matches }}</td>
                        <td class="pr-2 text-right">{{ Math.round(p.winrate * 100) }}%</td>
                        <td class="pr-2 text-right whitespace-nowrap">{{ duration(p.seconds) }}</td>
                        <td class="text-muted-foreground hidden text-right whitespace-nowrap sm:table-cell">{{ p.last ? day(p.last) : '—' }}</td>
                        <td class="pl-2 text-right">
                            <a :href="`https://steamcommunity.com/profiles/${p.steamid}`" target="_blank" rel="noreferrer" :title="t('Steam 主页')" :aria-label="t('Steam 主页')" class="text-muted-foreground hover:text-foreground inline-flex align-middle">
                                <ExternalLink class="size-4" aria-hidden="true" />
                            </a>
                        </td>
                    </tr>
                </tbody>
            </table>
        </div>
        <p class="text-muted-foreground mt-4">{{ t('根据 Leetify 比赛记录里的同队玩家统计（最多最近 100 场，只显示同队 2 场及以上），时长按回合数估算，头像来自 Steam。') }}</p>
    </template>
</template>
