import java.io.File;
import java.net.URL;
import java.net.URLClassLoader;
import java.util.Arrays;

/** Launch the unmodified historical javac, avoiding host JDK compiler delegation. */
public final class LegacyJavac {
    public static void main(String[] args) throws Exception {
        try (URLClassLoader loader = new URLClassLoader(
                new URL[] {new File(args[0]).toURI().toURL()}, ClassLoader.getPlatformClassLoader()) {
            @Override
            protected Class<?> loadClass(String name, boolean resolve) throws ClassNotFoundException {
                if (name.startsWith("com.sun.tools.javac.")) {
                    Class<?> loaded = findLoadedClass(name);
                    if (loaded == null) loaded = findClass(name);
                    if (resolve) resolveClass(loaded);
                    return loaded;
                }
                return super.loadClass(name, resolve);
            }
        }) {
            Class<?> compiler = Class.forName("com.sun.tools.javac.Main", true, loader);
            System.out.println("Compiler origin: " + compiler.getProtectionDomain().getCodeSource().getLocation());
            int status = (Integer) compiler.getMethod("compile", String[].class)
                .invoke(null, (Object) Arrays.copyOfRange(args, 1, args.length));
            System.exit(status);
        }
    }
}
