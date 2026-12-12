import java.io.File;
import java.io.PrintWriter;
import java.net.URL;
import java.net.URLClassLoader;
import java.util.Arrays;

/** Launch the pinned, unmodified Eclipse compiler in an isolated loader. */
public final class LegacyEcj {
    public static void main(String[] args) throws Exception {
        try (URLClassLoader loader = new URLClassLoader(
                new URL[] {new File(args[0]).toURI().toURL()}, ClassLoader.getPlatformClassLoader())) {
            Class<?> compiler = Class.forName("org.eclipse.jdt.internal.compiler.batch.Main", true, loader);
            System.out.println("Compiler origin: " + compiler.getProtectionDomain().getCodeSource().getLocation());
            Object instance = compiler.getConstructor(PrintWriter.class, PrintWriter.class, boolean.class)
                .newInstance(new PrintWriter(System.out, true), new PrintWriter(System.err, true), false);
            boolean success = (Boolean) compiler.getMethod("compile", String[].class)
                .invoke(instance, (Object) Arrays.copyOfRange(args, 1, args.length));
            System.exit(success ? 0 : 1);
        }
    }
}
