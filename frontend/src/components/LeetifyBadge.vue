<script setup>
    import { t } from '@/lib/i18n';
    import badgeDark from '@/assets/leetify-badge-dark.png';
    import badgeLight from '@/assets/leetify-badge-light.png';

    defineProps({ href: { type: String, required: true } });
</script>

<template>
    <a :href="href" target="_blank" rel="noreferrer" :title="t('在 Leetify 查看主页')" :aria-label="t('在 Leetify 查看主页')" class="inline-flex shrink-0">
        <img :src="badgeLight" :alt="t('数据来自 Leetify')" class="h-8 w-auto rounded dark:hidden" />
        <img :src="badgeDark" :alt="t('数据来自 Leetify')" class="hidden h-8 w-auto rounded dark:block" />
    </a>
</template>
