<script setup>
    defineProps({ at: { type: Object, default: null } });
</script>

<template>
    <div
        v-if="at"
        role="tooltip"
        class="bg-popover/95 text-popover-foreground pointer-events-none fixed z-50 max-w-72 -translate-x-1/2 -translate-y-full rounded-xl border border-border px-3 py-2 text-xs shadow-xl backdrop-blur-xl"
        :style="{ left: `${at.x}px`, top: `${at.y - 6}px` }">
        <slot />
    </div>
</template>
