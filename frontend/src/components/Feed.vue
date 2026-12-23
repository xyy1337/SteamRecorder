<script setup>
    import { t } from '@/lib/i18n';
    import { computed, ref } from 'vue';
    import EventList from '@/components/EventList.vue';
    import LeetifyBadge from '@/components/LeetifyBadge.vue';
    import { GROUPS } from '@/lib/events';

    const props = defineProps({ steamid: { type: String, required: true }, isTarget: { type: Boolean, default: false } });
    const kinds = ref('');
    const withFriends = ref(false);
    const cs2 = computed(() => kinds.value === 'cs2');
    const leetifyProfile = computed(() => `https://leetify.com/app/profile/${props.steamid}`);
    const chip = (on) => ['flex items-center gap-1.5 rounded-full border px-3.5 py-1.5 text-sm font-medium whitespace-nowrap transition-colors', on ? 'bg-primary text-primary-foreground border-primary shadow-sm' : 'border-border bg-card/50 hover:bg-accent hover:text-foreground'];
</script>

<template>
    <div class="mt-4 mb-3 flex flex-wrap items-center gap-2" role="group" :aria-label="t('筛选动态')">
        <template v-if="isTarget">
            <button type="button" :class="chip(!withFriends)" :aria-pressed="!withFriends" @click="withFriends = false">{{ t('只看目标') }}</button>
            <button type="button" :class="chip(withFriends)" :aria-pressed="withFriends" @click="withFriends = true">{{ t('目标和好友') }}</button>
            <span class="bg-border h-5 w-px" aria-hidden="true" />
        </template>
        <button type="button" :class="chip(!kinds)" :aria-pressed="!kinds" @click="kinds = ''">{{ t('全部') }}</button>
        <button v-for="g in GROUPS" :key="g.label" type="button" :class="chip(kinds === g.kinds.join())" :aria-pressed="kinds === g.kinds.join()" @click="kinds = g.kinds.join()">
            <component :is="g.icon" class="size-4" :style="{ color: kinds === g.kinds.join() ? undefined : g.color }" aria-hidden="true" />{{ t(g.label) }}
        </button>
    </div>
    <div v-if="cs2" class="mb-1 flex items-center justify-between gap-3 border-b border-border pb-2">
        <span class="text-muted-foreground text-xs font-semibold tracking-wider uppercase">{{ t('CS2 比赛记录') }}</span>
        <LeetifyBadge :href="leetifyProfile" />
    </div>
    <EventList :kinds="kinds" :steamid="withFriends ? '' : steamid" :friends-of="withFriends ? steamid : ''" />
</template>
