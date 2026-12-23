<script setup>
    import { ref } from 'vue';
    import { Button } from '@/components/ui/button';
    import { Input } from '@/components/ui/input';
    import { api } from '@/lib/api';
    import { useStore } from '@/store';

    const emit = defineEmits(['saved']);
    const store = useStore();
    const key = ref('');
    const error = ref('');
    const busy = ref(false);

    async function save() {
        busy.value = true;
        error.value = '';
        try {
            await api('/leetify_key', { method: 'POST', body: { key: key.value } });
            key.value = '';
            await store.refresh();
            emit('saved');
        } catch (err) {
            error.value = err.message;
        } finally {
            busy.value = false;
        }
    }
</script>

<template>
    <form @submit.prevent="save">
        <p class="mb-3">
            <a href="https://leetify.com/app/developer" target="_blank" rel="noreferrer" class="underline underline-offset-2">{{ t('打开 Leetify 的 API Key 申请页') }}</a><br />{{ t('登录 Leetify 账号，创建一个应用，把得到的 API Key 粘贴到这里。CS2 比赛记录来自 Leetify。') }}
        </p>
        <div class="flex gap-2">
            <Input v-model="key" type="password" autocomplete="off" required placeholder="Leetify API Key" aria-label="Leetify API Key" />
            <Button type="submit" :disabled="busy">{{ busy ? t('验证中…') : t('验证并保存') }}</Button>
        </div>
        <p v-if="error" role="alert" class="text-destructive mt-2">{{ error }}</p>
        <p class="text-muted-foreground mt-2">{{ t('Key 只保存在你的服务器上，保存后不再显示。') }}</p>
    </form>
</template>
