<script setup>
    import { t } from '@/lib/i18n';
    import { computed, ref } from 'vue';
    import EventList from '@/components/EventList.vue';
    import leetifyBadge from '@/assets/leetify-badge.png';
    import { GROUPS } from '@/lib/events';

    const props = defineProps({ steamid: { type: String, required: true }, isTarget: { type: Boolean, default: false } });
    const kinds = ref('');
    const withFriends = ref(false);
    const cs2 = computed(() => kinds.value === GROUPS.find((g) => g.kinds.includes('cs2')).kinds.join());
    const leetifyProfile = computed(() => `https://leetify.com/app/profile/${props.steamid}`);
    const chip = (on) => ['flex items-center gap-1.5 rounded-full border px-3 py-1 whitespace-nowrap', on ? 'bg-primary text-primary-foreground border-primary' : 'hover:bg-accent'];
</script>

<template>
    <div class="my-3 flex items-start justify-between gap-3">
        <div class="flex flex-wrap items-center gap-2" role="group" :aria-label="t('筛选动态')">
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
        <a v-if="cs2" :href="leetifyProfile" target="_blank" rel="noreferrer" :title="t('在 Leetify 查看主页')" :aria-label="t('在 Leetify 查看主页')" class="mt-0.5 shrink-0">
            <img :src="leetifyBadge" :alt="t('数据来自 Leetify')" class="h-8 w-auto rounded" />
        </a>
    </div>
    <EventList :kinds="kinds" :steamid="withFriends ? '' : steamid" :friends-of="withFriends ? steamid : ''" />
</template>
