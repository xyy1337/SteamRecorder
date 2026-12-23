<script setup>
    import { cn } from '@/lib/utils';

    const props = defineProps({
        class: { type: null, required: false }
    });
</script>

<template>
    <div data-slot="skeleton" :class="cn('animate-pulse rounded-xl bg-muted', props.class)" />
</template>
