FROM eclipse-temurin:17-jdk-alpine
WORKDIR /app
RUN echo 'public class Main { public static void main(String[] args) throws Exception { System.out.println("CKB Server running"); Thread.sleep(Long.MAX_VALUE); } }' > Main.java
RUN javac Main.java
EXPOSE 8080
CMD ["java", "Main"]
