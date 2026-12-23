<script setup>
    import { ref } from 'vue';
    import { useRouter } from 'vue-router';
    import { Button } from '@/components/ui/button';
    import { Input } from '@/components/ui/input';
    import { api } from '@/lib/api';
    import { useStore } from '@/store';

    const base = import.meta.env.BASE_URL;
    const store = useStore();
    const router = useRouter();
    const password = ref('');
    const error = ref('');
    const busy = ref(false);

    async function submit() {
        busy.value = true;
        error.value = '';
        try {
            await api('/login', { method: 'POST', body: { password: password.value } });
            store.typedPassword = password.value;
            await store.check();
            router.replace('/');
        } catch (err) {
            error.value = err.message;
        } finally {
            busy.value = false;
        }
    }
</script>

<template>
    <main class="relative flex min-h-dvh items-center justify-center overflow-hidden p-6">
        <div class="pointer-events-none absolute inset-0" aria-hidden="true">
            <div class="bg-primary/15 absolute -top-40 right-[-10%] size-[32rem] rounded-full blur-3xl"></div>
            <div class="bg-(--brand-2)/10 absolute -bottom-48 left-[-8%] size-[30rem] rounded-full blur-3xl"></div>
        </div>
        <form class="bg-card/80 relative w-full max-w-md rounded-2xl border border-border p-7 shadow-2xl shadow-black/10 backdrop-blur-xl" @submit.prevent="submit">
            <img :src="base + 'icon-160.png'" alt="" class="shadow-primary/25 mb-5 size-14 rounded-2xl shadow-lg ring-1 ring-white/10" />
            <h1 class="mb-6 text-2xl font-bold tracking-tight">{{ t('登录 SteamRecorder') }}</h1>
            <label for="password" class="mb-1.5 block text-sm font-medium">{{ t('密码') }}</label>
            <Input id="password" v-model="password" type="password" autocomplete="current-password" autofocus required class="h-11" />
            <p v-if="error" role="alert" class="text-destructive mt-2 text-sm">{{ error }}</p>
            <Button type="submit" class="mt-5 h-11 w-full font-semibold" :disabled="busy">{{ t('登录') }}</Button>
            <div class="text-muted-foreground bg-muted/50 mt-5 rounded-xl border border-border p-3 text-xs leading-relaxed">
                <span>{{ t('第一次登录用安装完成时显示的随机密码。忘记密码时，在服务器的 steamrecorder 目录运行：') }}</span>
                <code class="text-foreground/80 mt-1.5 block font-mono text-[10.5px] leading-relaxed break-words">docker compose exec steamrecorder steamrecorder reset-password</code>
            </div>
        </form>
    </main>
</template>
