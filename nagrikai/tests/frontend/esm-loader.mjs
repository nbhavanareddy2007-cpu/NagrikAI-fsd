// The frontend's own modules are browser ES modules. A package.json beside them may say
// "type": "commonjs" (Tailwind tooling), so tell Node to load them as ES modules here.
import { registerHooks } from 'node:module';

registerHooks({
  load(url, context, nextLoad) {
    if (url.startsWith('file:') && url.includes('/frontend/js/') && url.endsWith('.js')) {
      return { ...nextLoad(url, { ...context, format: 'module' }), format: 'module' };
    }
    return nextLoad(url, context);
  },
});
