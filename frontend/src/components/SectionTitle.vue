<script setup>
    import { ExternalLink } from '@lucide/vue';

    defineProps({ href: { type: String, required: true } });
</script>

<template>
    <div class="mb-2 flex items-center justify-between gap-3">
        <h2 class="flex items-center gap-2 text-base font-semibold"><span class="bg-primary h-4 w-1 rounded-full" aria-hidden="true"></span><slot /></h2>
        <a :href="href" target="_blank" rel="noreferrer" class="text-primary flex items-center gap-1 text-xs underline-offset-2 hover:underline">{{ t('在 Steam 上看') }}<ExternalLink class="size-3.5" aria-hidden="true" /></a>
    </div>
</template>
