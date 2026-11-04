package com.yuedong.sport;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.cloud.client.discovery.EnableDiscoveryClient;

@EnableDiscoveryClient
@SpringBootApplication(scanBasePackages = {"com.yuedong.sport", "com.yuedong.common"})
@MapperScan("com.yuedong.sport.mapper")
public class SportApplication {
    public static void main(String[] args) {
        SpringApplication.run(SportApplication.class, args);
    }
}
