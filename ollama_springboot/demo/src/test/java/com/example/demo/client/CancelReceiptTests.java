package com.example.demo.client;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.Duration;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatusCode;
import org.springframework.web.client.RestTemplate;
import org.springframework.web.reactive.function.client.ClientResponse;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

import static org.assertj.core.api.Assertions.assertThat;

class CancelReceiptTests {
    @ParameterizedTest
    @CsvSource(delimiter = '|', textBlock = """
            200 | {"status":"CANCELLED","session_id":"s","wait_id":"w"} | ACKNOWLEDGED
            200 | {"status":"CANCELLED","session_id":"wrong","wait_id":"w"} | RETRY
            200 | {"status":"CANCELLED","session_id":"s","wait_id":"wrong"} | RETRY
            200 | {"status":"CANCELLED","session_id":"s"} | RETRY
            200 | {"status":"success","session_id":"s","wait_id":"w"} | RETRY
            409 | {"detail":{"code":"stale_wait"}} | STALE
            409 | {"detail":{"code":"busy"}} | RETRY
            409 | {"detail":"Task has been cancelled"} | RETRY
            503 | {"status":"CANCELLED","session_id":"s","wait_id":"w"} | RETRY
            """)
    void acceptsOnlyMatchingReceiptsAndRecognizesExplicitStaleWaits(
            int httpStatus, String json, FastApiClient.CancelReply expected) {
        WebClient transport = WebClient.builder().exchangeFunction(request -> Mono.just(
                ClientResponse.create(HttpStatusCode.valueOf(httpStatus))
                        .header(HttpHeaders.CONTENT_TYPE, "application/json").body(json).build())).build();
        var client = new FastApiClient(new RestTemplate(), transport, new ObjectMapper(), "http://agent",
                "/recommend", "/stream", "/confirm", "/confirm/stream", "/state", Duration.ofSeconds(1), 1000);
        try {
            assertThat(client.cancelWaiting("s", "w", "w")).isEqualTo(expected);
        } finally {
            client.stopShadowExecutor();
        }
    }
}
