<script setup>
    import { ExternalLink } from '@lucide/vue';
    import { onMounted, ref } from 'vue';
    import { api } from '@/lib/api';
    import { day, duration } from '@/lib/format';
    import { t } from '@/lib/i18n';
    import LoadState from './LoadState.vue';
    import Person from './Person.vue';

    const props = defineProps({ steamid: { type: String, required: true } });
    const rows = ref(null);
    const error = ref('');

    async function load() {
        error.value = '';
        try {
            rows.value = await api(`/profiles/${props.steamid}/cs2-teammates`);
        } catch (err) {
            error.value = err.message;
        }
    }
    onMounted(load);
</script>

<template>
    <LoadState v-if="!rows" :error="error" @retry="load" />
    <p v-else-if="!rows.length" class="text-muted-foreground py-6">{{ t('还没有读到 CS 队友数据。') }}</p>
    <template v-else>
        <div class="bg-card/60 overflow-hidden rounded-2xl border border-border">
            <div class="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                <h2 class="text-base font-semibold">{{ t('CS 队友') }}</h2>
                <span class="text-muted-foreground text-xs">{{ t('来自 Leetify 最近 100 场比赛') }}</span>
            </div>
            <div class="overflow-x-auto">
                <table class="w-full text-sm [&_td]:px-3 [&_td:first-child]:pl-4 [&_td:last-child]:pr-4 [&_th]:px-3 [&_th:first-child]:pl-4 [&_th:last-child]:pr-4">
                    <thead class="bg-muted/40 text-left">
                        <tr class="border-y border-border">
                            <th class="py-2.5 font-medium">{{ t('队友') }}</th>
                            <th class="text-right font-medium">{{ t('同队场次') }}</th>
                            <th class="text-right font-medium">{{ t('胜率') }}</th>
                            <th class="text-right font-medium">{{ t('一起玩时长') }}</th>
                            <th class="hidden text-right font-medium sm:table-cell">{{ t('最近同队') }}</th>
                            <th class="w-6"><span class="sr-only">{{ t('Steam 主页') }}</span></th>
                        </tr>
                    </thead>
                    <tbody>
                        <tr v-for="p in rows" :key="p.steamid" class="border-b border-border/70 last:border-b-0">
                            <td class="py-2.5">
                                <RouterLink v-if="p.tracked" :to="`/u/${p.steamid}`" class="flex items-center gap-2.5 font-medium hover:underline">
                                    <Person :person="{ name: p.name, avatar: p.avatar }" size="size-8" :dot="false" />{{ p.name }}
                                </RouterLink>
                                <span v-else class="flex items-center gap-2.5">
                                    <Person :person="{ name: p.name, avatar: p.avatar }" size="size-8" :dot="false" /><span class="font-medium">{{ p.name }}</span>
                                </span>
                            </td>
                            <td class="text-right tabular-nums">{{ p.matches }}</td>
                            <td class="text-right tabular-nums">{{ Math.round(p.winrate * 100) }}%</td>
                            <td class="text-right whitespace-nowrap tabular-nums">{{ duration(p.seconds) }}</td>
                            <td class="text-muted-foreground hidden text-right whitespace-nowrap sm:table-cell">{{ p.last ? day(p.last) : '—' }}</td>
                            <td class="text-right">
                                <a :href="`https://steamcommunity.com/profiles/${p.steamid}`" target="_blank" rel="noreferrer" :title="t('Steam 主页')" :aria-label="t('Steam 主页')" class="text-muted-foreground hover:text-primary inline-flex align-middle transition-colors">
                                    <ExternalLink class="size-4" aria-hidden="true" />
                                </a>
                            </td>
                        </tr>
                    </tbody>
                </table>
            </div>
        </div>
        <p class="text-muted-foreground mt-4 text-xs">{{ t('根据 Leetify 比赛记录里的同队玩家统计（最多最近 100 场），时长按回合数估算。') }}</p>
    </template>
</template>
