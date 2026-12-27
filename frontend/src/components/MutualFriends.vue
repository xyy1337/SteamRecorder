<script setup>
    import { ref } from 'vue';
    import { mutualHint, mutualLabel } from '@/lib/format';
    import { t } from '@/lib/i18n';

    const props = defineProps({
        friend: { type: Object, required: true },
        unknown: { type: String, default: '–' }
    });
    const open = ref(false);
</script>

<template>
    <div class="text-right">
        <button v-if="friend.mutual" type="button" class="hover:underline" :aria-expanded="open" :title="mutualHint(friend)" @click="open = !open">
            {{ mutualLabel(friend, unknown) }}
        </button>
        <span v-else :title="mutualHint(friend)">{{ mutualLabel(friend, unknown) }}</span>
        <ul v-if="open && friend.mutual_friends?.length" class="mt-1 space-y-1 text-left">
            <li v-for="m in friend.mutual_friends" :key="m.steamid">
                <RouterLink :to="`/u/${m.steamid}`" class="inline-flex items-center gap-2 hover:underline">
                    <img v-if="m.avatar" :src="m.avatar" alt="" class="size-5 rounded-sm" />
                    <span class="break-all">{{ m.name ?? m.steamid }}</span>
                </RouterLink>
            </li>
        </ul>
        <p v-else-if="open" class="text-muted-foreground mt-1 text-xs">{{ t('没有共同好友。') }}</p>
    </div>
</template>
